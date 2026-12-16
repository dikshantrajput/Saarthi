"""Accessibility tree and menu bar: read and press UI elements by name, no screenshots.

get_ui (snapshot) lists what the person sees in the page, not the browser around it: in browsers
and Electron apps it starts at the AXWebArea(s), like read_text, and walks deep (Gmail's reply box
sits about 45 levels down). Its first line is the focused element, so after pressing Reply the
planner sees where typing will go. The browser's own controls are listed only when the page had
nothing that matched.
"""

from __future__ import annotations

import re
import time

from saarthi import overlay_client as fx
from saarthi.errors import AXPermissionError
from saarthi.keyboard import type_text
from saarthi.macos import BROWSERS
from saarthi.macos import norm as _norm

INTERACTIVE = {
    "AXButton", "AXLink", "AXTextField", "AXTextArea", "AXSearchField", "AXComboBox",
    "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXTab",
    "AXDisclosureTriangle", "AXSlider", "AXSwitch", "AXToggle", "AXCell", "AXRow", "AXImage",
    "AXStaticText", "AXHeading",
}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}

# AXError codes (HIServices/AXError.h)
AX_SUCCESS = 0
AX_CANNOT_COMPLETE = -25204   # the app didn't answer, or (with every app) the permission is stale
AX_API_DISABLED = -25211      # this process isn't trusted for accessibility
AX_NO_VALUE = -25212

PAGE_DEPTH = 60      # how deep to walk inside a web page
FRAME_DEPTH = 30     # how deep to walk a native window or the browser frame
NODE_BUDGET = 6000   # elements visited per get_ui
SNAPSHOT_SECS = 4.0  # time per get_ui
BROWSER_APPS = set(BROWSERS.values()) | {"Chromium", "Opera", "Vivaldi", "Google Chrome Canary", "Zen", "Dia"}


def shortcut_text(char, mods) -> str:
    """AXMenuItemCmdChar + AXMenuItemCmdModifiers -> 'cmd+shift+n' (same format as the key tool)."""
    if not char:
        return ""
    mods = int(mods or 0)
    parts = []
    if mods & 4:
        parts.append("ctrl")
    if mods & 2:
        parts.append("alt")
    if mods & 1:
        parts.append("shift")
    if not mods & 8:
        parts.append("cmd")
    return "+".join(parts + [str(char).lower()])


class _Budget:
    """Nodes and seconds one walk may spend; `hit` says it stopped early."""

    def __init__(self, nodes: int, secs: float):
        self.nodes, self.deadline, self.hit = nodes, time.time() + secs, False

    def spend(self) -> bool:
        self.nodes -= 1
        if self.nodes < 0 or time.time() > self.deadline:
            self.hit = True
        return not self.hit


class AX:
    def __init__(self, AS=None, ws=None):
        if AS is None:
            import ApplicationServices as AS
        if ws is None:
            from AppKit import NSWorkspace
            ws = NSWorkspace.sharedWorkspace()
        self.AS = AS
        self.ws = ws
        self.cache: dict[int, tuple[object, str]] = {}   # id -> (element, label)
        self.roles: dict[int, str] = {}                   # id -> AXRole, to find a stale element again
        self.cache_app: str = ""                          # app the cached ids belong to
        self.refound: set[int] = set()                    # ids re-found by name after the UI changed
        self._web_apps: dict[int, bool] = {}

    def attr(self, el, name):
        err, val = self.AS.AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None

    def attr_err(self, el, name) -> tuple[int, object]:
        err, val = self.AS.AXUIElementCopyAttributeValue(el, name, None)
        return err, (val if err == 0 else None)

    def point(self, el) -> tuple[float, float, float, float] | None:
        pos, size = self.attr(el, "AXPosition"), self.attr(el, "AXSize")
        if pos is None or size is None:
            return None
        _, p = self.AS.AXValueGetValue(pos, self.AS.kAXValueCGPointType, None)
        _, s = self.AS.AXValueGetValue(size, self.AS.kAXValueCGSizeType, None)
        return p.x, p.y, s.width, s.height

    @staticmethod
    def same(a, b) -> bool:
        if a is None or b is None:
            return False
        if a is b:
            return True
        try:
            from CoreFoundation import CFEqual
            return bool(CFEqual(a, b))
        except Exception:
            return a == b

    def app_for(self, name: str | None):
        apps = self.ws.runningApplications()
        if name:
            low = name.lower()
            for a in apps:
                n = a.localizedName() or ""
                if n.lower() == low or BROWSERS.get(low, "").lower() == n.lower():
                    return a
            for a in apps:
                if low in (a.localizedName() or "").lower():
                    return a
            return None
        return self.ws.frontmostApplication()

    def frontmost(self) -> str:
        a = self.ws.frontmostApplication()
        return a.localizedName() if a else "?"

    def running_apps(self) -> list[str]:
        return sorted({a.localizedName() for a in self.ws.runningApplications()
                       if a.activationPolicy() == 0 and a.localizedName()})

    def _is_web(self, app) -> bool:
        """Browsers and Electron apps: their content is a web page (AXWebArea)."""
        pid = app.processIdentifier()
        if pid not in self._web_apps:
            web = (app.localizedName() or "") in BROWSER_APPS
            if not web:
                try:
                    import os
                    path = str(app.bundleURL().path())
                    web = os.path.isdir(os.path.join(path, "Contents/Frameworks/Electron Framework.framework"))
                except Exception:
                    web = False
            self._web_apps[pid] = web
        return self._web_apps[pid]

    # ---- the window, and honest errors when it can't be read ------------- #

    def _root(self, app):
        root = self.AS.AXUIElementCreateApplication(app.processIdentifier())
        self.AS.AXUIElementSetAttributeValue(root, "AXManualAccessibility", True)  # Chromium/Electron
        return root

    def front_window(self, root, name: str):
        """The app's focused (or first) window; None only when it really has no window.
        A refused call is a missing or stale permission, not 'no open window'."""
        errs = []
        for attempt in range(2):
            err, win = self.attr_err(root, "AXFocusedWindow")
            if err == AX_SUCCESS and win is not None:
                return win
            err2, wins = self.attr_err(root, "AXWindows")
            if err2 == AX_SUCCESS and wins:
                return wins[0]
            errs = [err, err2]
            if AX_API_DISABLED in errs:
                raise AXPermissionError(f"{name}: AX error {AX_API_DISABLED}")
            if err2 == AX_SUCCESS or err2 == AX_NO_VALUE:
                return None                      # the app answered: it has no window
            if AX_CANNOT_COMPLETE in errs and attempt == 0:
                time.sleep(0.3)                  # a busy app: ask once more
                continue
            break
        if AX_CANNOT_COMPLETE in errs and not self.trusted_probe():
            raise AXPermissionError(f"{name}: AX error {AX_CANNOT_COMPLETE}, and Finder doesn't answer either")
        if AX_CANNOT_COMPLETE in errs:
            raise ValueError(f"{name} isn't answering accessibility requests right now (it may be busy). "
                             "Wait a moment and try again.")
        raise ValueError(f"couldn't read {name}'s windows (AX error {errs[-1]})")

    def trusted_probe(self) -> bool:
        """A real check that accessibility calls work: Finder's windows can be read.
        AXIsProcessTrusted alone can say yes while macOS refuses every call (a stale grant)."""
        finder = next((a for a in self.ws.runningApplications()
                       if str(a.bundleIdentifier() or "") == "com.apple.finder"), None)
        if finder is None:
            return True  # can't tell
        err, _ = self.attr_err(self.AS.AXUIElementCreateApplication(finder.processIdentifier()), "AXWindows")
        return err not in (AX_API_DISABLED, AX_CANNOT_COMPLETE)

    def probe_front(self) -> bool:
        """Accessibility calls really work: the frontmost app's windows can be read (Finder's,
        if the frontmost app is busy). Used at startup instead of trusting AXIsProcessTrusted."""
        app = self.ws.frontmostApplication()
        if app is None:
            return self.trusted_probe()
        err, _ = self.attr_err(self.AS.AXUIElementCreateApplication(app.processIdentifier()), "AXWindows")
        if err == AX_API_DISABLED:
            return False
        if err == AX_CANNOT_COMPLETE:
            return self.trusted_probe()
        return True

    # ---- window contents ------------------------------------------------ #

    def _describe(self, el, role: str) -> tuple[str, str]:
        """(label, value) of one element, the way get_ui shows it."""
        parts: list[str] = []
        for x in (self.attr(el, "AXTitle"), self.attr(el, "AXDescription"),
                  self.attr(el, "AXPlaceholderValue"), self.attr(el, "AXHelp")):
            x = " ".join(str(x).split()) if x else ""
            if x and not any(x in p for p in parts):
                parts.append(x)
        label = " | ".join(parts)
        secure = self.attr(el, "AXSubrole") == "AXSecureTextField"
        value = None if secure else self.attr(el, "AXValue")  # never read password fields
        value = " ".join(str(value).split())[:80] if value not in (None, "") else ""
        if secure:
            label = (label + " (password field)").strip()
        if role == "AXStaticText":
            label, value = (value or label), ""
        return label, value

    def _walk(self, roots: list, q: str, limit: int, budget: _Budget, max_depth: int,
              skip_web: bool = False, skip=None) -> list[tuple[object, str, str, str]]:
        """Matching elements under roots, in reading order: (element, role, label, value).
        skip_web: don't go into web pages (they were walked already); skip: an element not to list."""
        found: list = []
        stack = [(r, 0) for r in reversed(roots)]
        while stack and len(found) < limit:
            if not budget.spend():
                break
            el, depth = stack.pop()
            role = self.attr(el, "AXRole") or ""
            if skip_web and role == "AXWebArea":
                continue
            if role in INTERACTIVE and not self.same(el, skip):
                label, value = self._describe(el, role)
                geo = self.point(el)
                visible = geo is not None and geo[2] > 1 and geo[3] > 1
                if (label or value or role in TEXT_ROLES) and visible and (not q or q in _norm(f"{label} {value}")):
                    found.append((el, role, label, value))
            if depth < max_depth:
                kids = self.attr(el, "AXChildren") or []
                stack.extend((c, depth + 1) for c in reversed(list(kids)))
        return found

    def _add(self, el, role: str, label: str) -> int:
        i = len(self.cache) + 1
        self.cache[i] = (el, label)
        self.roles[i] = role
        return i

    @staticmethod
    def _line(i: int, role: str, label: str, value: str) -> str:
        if role == "AXStaticText":
            return f"[{i}] text {label[:100]!r}"
        return f"[{i}] {role[2:].lower()} {label[:80]!r}" + (f" value={value!r}" if value else "")

    def snapshot(self, app_name: str | None, query: str | None, limit: int = 150) -> str:
        app = self.app_for(app_name)
        if app is None:
            return f"No running app matching {app_name!r}. Running apps: " + ", ".join(self.running_apps())
        name = app.localizedName() or "?"
        root = self._root(app)
        win = self.front_window(root, name)
        if win is None:
            return f"{name} has no open window."

        self.cache.clear()
        self.roles.clear()
        self.refound.clear()
        self.cache_app = name
        q = _norm(query or "")
        budget = _Budget(NODE_BUDGET, SNAPSHOT_SECS)

        # what typing goes into: always first, so the planner never has to search for it
        focus = self.attr(root, "AXFocusedUIElement")
        focus_line = "focus: none"
        if focus is not None:
            role = self.attr(focus, "AXRole") or ""
            label, value = self._describe(focus, role)
            if role:
                focus_line = "focus: " + self._line(self._add(focus, role, label), role, label, value)

        webs = self._find_role(win, "AXWebArea") if self._is_web(app) else []
        page = self._walk(webs, q, limit, budget, PAGE_DEPTH, skip=focus) if webs else []
        frame: list = []
        if not webs:
            frame = self._walk([win], q, limit, budget, FRAME_DEPTH, skip=focus)
        elif not page and not budget.hit:  # nothing in the page: maybe it's a browser control
            frame = self._walk([win], q, limit, budget, FRAME_DEPTH, skip_web=True, skip=focus)

        lines = [focus_line]
        for el, role, label, value in page:
            lines.append(self._line(self._add(el, role, label), role, label, value))
        if frame and webs:
            lines.append("browser controls (outside the page):")
        for el, role, label, value in frame:
            lines.append(self._line(self._add(el, role, label), role, label, value))

        n = len(page) + len(frame)
        title = self.attr(win, "AXTitle") or ""
        head = f"App: {name}  Window: {title!r}  ({n} elements"
        head += f" matching {query!r})" if q else ")"
        if budget.hit:
            head += "  (partial list: ran out of time or elements before the end; a query narrows it)"
        elif n >= limit:
            head += f"  (first {limit}; a query narrows it)"
        if not n:
            head += "\nNo matching elements. Try without query, try list_menus, or look at the screen."
        return head + "\n" + "\n".join(lines)

    def read_text(self, app_name: str | None, max_chars: int = 4000, skip_apps=()) -> str:
        """The text of the front window, in reading order: what a person would read, not what
        they could click. Web pages and emails: only the page (AXWebArea), not the browser's tabs
        and toolbar. Runs of inline text (a sentence with a link in it) become one line; repeated
        lines are kept once; password fields are never read. Capped at max_chars."""
        app = self.app_for(app_name)
        if app is None:
            return f"No running app matching {app_name!r}. Running apps: " + ", ".join(self.running_apps())
        name = app.localizedName() or "?"
        if name in skip_apps:
            return f"Not reading {name}: it is where the agent runs and can hold secrets."
        root = self._root(app)
        win = self.front_window(root, name)
        if win is None:
            return f"{name} has no open window."

        text, cut = "", False
        for attempt in range(4):  # a page that just started loading may have no text yet
            webs = self._find_role(win, "AXWebArea")
            text, cut = self._collect_text(webs or [win], max_chars)
            busy = any(self.attr(w, "AXElementBusy") for w in webs)
            if text and not busy:
                break
            if attempt < 3:
                time.sleep(0.7)
        title = self.attr(win, "AXTitle") or ""
        head = f"Text of {name}, window {title!r} ({len(text)} chars{', cut at the limit' if cut else ''})"
        return head + "\n" + (text or "(no readable text; the content may be drawn, e.g. a canvas or an image)")

    def focused_text(self) -> tuple[str | None, str]:
        """(text in the focused field of the frontmost app, its selected text). The text is None when
        it can't be read (no field, a password field, no accessibility). The screen route checks it
        before typing, so it doesn't type the same reply twice."""
        app = self.ws.frontmostApplication()
        if app is None:
            return None, ""
        el = self.attr(self._root(app), "AXFocusedUIElement")
        if el is None or self.attr(el, "AXSubrole") == "AXSecureTextField":
            return None, ""
        v, sel = self.attr(el, "AXValue"), self.attr(el, "AXSelectedText")
        return (v if isinstance(v, str) else None), (sel if isinstance(sel, str) else "")

    def window_rect(self, app_name: str | None) -> tuple[str, tuple[float, float, float, float]]:
        """(app name, (x, y, w, h)) of the app's front window in screen points."""
        app = self.app_for(app_name)
        if app is None:
            raise ValueError(f"No running app matching {app_name!r}")
        name = app.localizedName() or "?"
        win = self.front_window(self._root(app), name)
        geo = self.point(win) if win is not None else None
        if geo is None or geo[2] < 2 or geo[3] < 2:
            raise ValueError(f"{name} has no open window")
        return name, geo

    def _find_role(self, el, role: str, limit: int = 4) -> list:
        """Elements with this role under el, breadth first, not looking inside a match."""
        found: list = []
        queue = [(el, 0)]
        visited = 0
        while queue and len(found) < limit and visited < 3000:
            node, depth = queue.pop(0)
            visited += 1
            if self.attr(node, "AXRole") == role:
                found.append(node)
                continue
            if depth < 25:
                queue.extend((c, depth + 1) for c in self.attr(node, "AXChildren") or [])
        return found

    def _inline_text(self, el, depth: int = 0) -> str:
        """All text inside a link (or another inline element), as one string."""
        own = self.attr(el, "AXValue") if self.attr(el, "AXRole") == "AXStaticText" else None
        if isinstance(own, str) and own.strip():
            return own
        parts = [self._inline_text(c, depth + 1) for c in (self.attr(el, "AXChildren") or [])] if depth < 4 else []
        joined = " ".join(p for p in parts if p)
        return joined or str(self.attr(el, "AXTitle") or self.attr(el, "AXDescription") or "")

    def _collect_text(self, roots: list, max_chars: int) -> tuple[str, bool]:
        lines: list[str] = []
        seen: set[str] = set()
        size = 0
        cut = False
        visited = 0
        deadline = time.time() + 6.0

        def add(raw: str) -> None:
            nonlocal size, cut
            for part in str(raw).splitlines():
                t = " ".join(part.split())
                if not t or t in seen or cut:
                    continue
                seen.add(t)
                if size + len(t) + 1 > max_chars:
                    room = max_chars - size - 1
                    if room > 40:
                        lines.append(t[:room].rstrip() + "…")
                    cut = True
                    return
                lines.append(t)
                size += len(t) + 1

        def walk(el, depth: int) -> None:
            nonlocal visited
            run: list[str] = []
            for child in self.attr(el, "AXChildren") or []:
                visited += 1
                if cut or visited > 25000 or time.time() > deadline:
                    break
                role = self.attr(child, "AXRole") or ""
                if role == "AXStaticText":
                    v = self.attr(child, "AXValue") or self.attr(child, "AXTitle") or ""
                    if str(v).strip():
                        run.append(str(v))
                    continue
                if role == "AXLink":
                    run.append(self._inline_text(child))
                    continue
                if run:  # a block starts: what came before is one line
                    add(" ".join(run))
                    run = []
                if role in ("AXScrollBar", "AXMenuBar", "AXMenu", "AXToolbar"):
                    continue
                if role in TEXT_ROLES:
                    if self.attr(child, "AXSubrole") != "AXSecureTextField":  # never read password fields
                        v = self.attr(child, "AXValue")
                        if isinstance(v, str):
                            add(v)
                    continue
                if depth < 60:
                    walk(child, depth + 1)
            if run:
                add(" ".join(run))

        for r in roots:
            if cut:
                break
            walk(r, 0)
        return "\n".join(lines), cut

    def find_by_label(self, app_name: str | None, label: str) -> int:
        """Id of the element whose label matches exactly (used to replay recipes,
        where the old [id] numbers mean nothing). Raises if not found."""
        first = label.split(" | ")[0]
        self.snapshot(app_name, first or None, limit=400)
        for i, (_, lab) in self.cache.items():
            if lab == label:
                return i
        for i, (_, lab) in self.cache.items():
            if _norm(lab) == _norm(label):
                return i
        raise ValueError(f"no element labelled {label!r} in {app_name or 'the frontmost app'} now")

    def label_of(self, i: int) -> str:
        return self.cache.get(i, (None, ""))[1]

    def _refind(self, i: int):
        """The element [i] stood for, looked up again by the same label and role after the page
        changed under it (e.g. Gmail re-rendering its inbox while loading). One match or None."""
        _, label = self.cache[i]
        role = self.roles.get(i)
        if not label or not role:
            return None
        app = self.app_for(self.cache_app or None)
        if app is None:
            return None
        time.sleep(0.3)  # let the page settle
        win = self.front_window(self._root(app), app.localizedName() or "?")
        if win is None:
            return None
        webs = self._find_role(win, "AXWebArea") if self._is_web(app) else []
        q = _norm(label.split(" | ")[0])
        budget = _Budget(NODE_BUDGET, SNAPSHOT_SECS)
        hits = self._walk(webs or [win], q, 20, budget, PAGE_DEPTH if webs else FRAME_DEPTH)
        hits = [h for h in hits if h[1] == role and h[2] == label]
        return hits[0][0] if len(hits) == 1 else None

    def _el(self, i: int, refind: bool = False):
        if i not in self.cache:
            raise ValueError(f"no element [{i}] in the latest UI list; use an id from the newest list or call get_ui")
        el, label = self.cache[i]
        # re-check right before acting: refuse if the element vanished or now shows something else
        if self.attr(el, "AXRole") is None:
            new = self._refind(i) if refind else None
            if new is None:
                raise ValueError(f"element [{i}] {label!r} is gone (UI changed); use the newest UI list")
            self.cache[i] = (new, label)
            self.refound.add(i)
            el = new
        now = " | ".join(" ".join(str(x).split()) for x in (self.attr(el, "AXTitle"), self.attr(el, "AXDescription")) if x)
        if now and label and now.split(" | ")[0] not in label:
            raise ValueError(f"element [{i}] changed from {label!r} to {now!r}; use the newest UI list")
        return el

    def _note(self, i: int) -> str:
        return " (the page had changed under it; found it again by its name)" if i in self.refound else ""

    def rect(self, i: int) -> tuple[float, float, float, float] | None:
        return self.point(self._el(i))

    def press(self, i: int) -> str:
        el = self._el(i, refind=True)
        geo = self.point(el)
        if geo:
            fx.box(*geo, label=self.label_of(i)[:40], secs=1.2, color="green")
        if self.AS.AXUIElementPerformAction(el, "AXPress") == 0:
            if geo:
                fx.click(geo[0] + geo[2] / 2, geo[1] + geo[3] / 2, color="green")
            return f"pressed [{i}] {self.label_of(i)!r}" + self._note(i)
        return self.click(i) + self._note(i)

    def highlight(self, i: int, note: str | None, seconds: float, color: str) -> str:
        geo = self.rect(i)
        if geo is None:
            raise ValueError(f"element [{i}] has no position on screen")
        fx.box(*geo, label=(note or self.label_of(i))[:60], secs=seconds, color=color)
        return f"highlighted [{i}] {self.label_of(i)!r} for {seconds:.0f}s"

    def click(self, i: int) -> str:
        import pyautogui
        geo = self.point(self._el(i, refind=True))
        if geo is None:
            raise ValueError(f"element [{i}] has no position")
        x, y, w, h = geo
        fx.glide(x + w / 2, y + h / 2)
        pyautogui.click()
        fx.click(x + w / 2, y + h / 2)
        return f"clicked [{i}] at ({x + w / 2:.0f}, {y + h / 2:.0f})"

    def fill(self, i: int, text: str, submit: bool) -> str:
        import pyautogui
        self.AS.AXUIElementSetAttributeValue(self._el(i, refind=True), "AXFocused", True)
        self.click(i)
        time.sleep(0.1)
        pyautogui.hotkey("command", "a")
        type_text(text)
        if submit:
            pyautogui.press("enter")
        return f"filled [{i}] with {text!r}" + (" and pressed Return" if submit else "") + self._note(i)

    # ---- menu bar -------------------------------------------------------- #

    def _menu_bar(self, app_name: str | None):
        app = self.app_for(app_name)
        if app is None:
            raise ValueError(f"No running app matching {app_name!r}. Running: {', '.join(self.running_apps())}")
        root = self.AS.AXUIElementCreateApplication(app.processIdentifier())
        err, bar = self.attr_err(root, "AXMenuBar")
        if err == AX_API_DISABLED:
            raise AXPermissionError(f"{app.localizedName()}: AX error {err}")
        if bar is None:
            raise ValueError(f"{app.localizedName()} has no readable menu bar")
        return app, bar

    def list_menus(self, app_name: str | None, query: str | None, limit: int = 250) -> str:
        app, bar = self._menu_bar(app_name)
        q = _norm(query or "")
        lines: list[str] = []

        def walk(menu_el, path: list[str], depth: int) -> None:
            for item in self.attr(menu_el, "AXChildren") or []:
                if len(lines) >= limit:
                    return
                title = self.attr(item, "AXTitle") or ""
                if not title:
                    continue  # separator
                sub = [c for c in (self.attr(item, "AXChildren") or []) if self.attr(c, "AXRole") == "AXMenu"]
                full = path + [title]
                if sub and depth < 4:
                    walk(sub[0], full, depth + 1)
                    continue
                text = " > ".join(full)
                if q and q not in _norm(text):
                    continue
                keys = shortcut_text(self.attr(item, "AXMenuItemCmdChar"), self.attr(item, "AXMenuItemCmdModifiers"))
                enabled = self.attr(item, "AXEnabled")
                lines.append(text + (f"   [{keys}]" if keys else "") + ("" if enabled in (None, True) else "   (disabled)"))

        for top in self.attr(bar, "AXChildren") or []:
            title = self.attr(top, "AXTitle") or ""
            menus = self.attr(top, "AXChildren") or []
            if title and menus:
                walk(menus[0], [title], 1)
        head = f"Menus of {app.localizedName()} ({len(lines)} items" + (f" matching {query!r})" if q else ")")
        return head + "\n" + "\n".join(lines)

    def press_menu(self, app_name: str | None, path: str) -> str:
        app, bar = self._menu_bar(app_name)
        wanted = [_norm(p) for p in re.split(r"\s*>\s*", path) if p.strip()]
        if not wanted:
            raise ValueError("empty menu path")

        def pick(children, name):
            items = [(c, _norm(self.attr(c, "AXTitle") or "")) for c in children]
            for exact in (True, False):
                for c, t in items:
                    if t and (t == name if exact else t.startswith(name)):
                        return c
            return None

        el = pick(self.attr(bar, "AXChildren") or [], wanted[0])
        for name in wanted[1:]:
            if el is None:
                break
            menus = [c for c in (self.attr(el, "AXChildren") or []) if self.attr(c, "AXRole") == "AXMenu"]
            el = pick(self.attr(menus[0], "AXChildren") or [], name) if menus else None
        if el is None:
            raise ValueError(f"menu item {path!r} not found in {app.localizedName()}; call list_menus")
        if self.attr(el, "AXEnabled") is False:
            raise ValueError(f"menu item {path!r} is disabled right now")
        app.activateWithOptions_(2)  # NSApplicationActivateIgnoringOtherApps
        time.sleep(0.15)
        err = self.AS.AXUIElementPerformAction(el, "AXPress")
        if err != 0:
            raise RuntimeError(f"pressing {path!r} failed (AX error {err})")
        return f"pressed menu {path!r} in {app.localizedName()}"
