"""Accessibility tree and menu bar: read and press UI elements by name, no screenshots."""

from __future__ import annotations

import re
import time

from macpilot import overlay_client as fx
from macpilot.keyboard import type_text
from macpilot.macos import BROWSERS
from macpilot.macos import norm as _norm

INTERACTIVE = {
    "AXButton", "AXLink", "AXTextField", "AXTextArea", "AXSearchField", "AXComboBox",
    "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXMenuItem", "AXTab",
    "AXDisclosureTriangle", "AXSlider", "AXSwitch", "AXToggle", "AXCell", "AXRow", "AXImage",
    "AXStaticText", "AXHeading",
}
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}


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


class AX:
    def __init__(self):
        import ApplicationServices as AS
        from AppKit import NSWorkspace
        self.AS = AS
        self.ws = NSWorkspace.sharedWorkspace()
        self.cache: dict[int, tuple[object, str]] = {}   # id -> (element, label)
        self.cache_app: str = ""                          # app the cached ids belong to

    def attr(self, el, name):
        err, val = self.AS.AXUIElementCopyAttributeValue(el, name, None)
        return val if err == 0 else None

    def point(self, el) -> tuple[float, float, float, float] | None:
        pos, size = self.attr(el, "AXPosition"), self.attr(el, "AXSize")
        if pos is None or size is None:
            return None
        _, p = self.AS.AXValueGetValue(pos, self.AS.kAXValueCGPointType, None)
        _, s = self.AS.AXValueGetValue(size, self.AS.kAXValueCGSizeType, None)
        return p.x, p.y, s.width, s.height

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

    # ---- window contents ------------------------------------------------ #

    def snapshot(self, app_name: str | None, query: str | None, limit: int = 150) -> str:
        app = self.app_for(app_name)
        if app is None:
            return f"No running app matching {app_name!r}. Running apps: " + ", ".join(self.running_apps())
        root = self.AS.AXUIElementCreateApplication(app.processIdentifier())
        self.AS.AXUIElementSetAttributeValue(root, "AXManualAccessibility", True)  # Chromium/Electron
        win = self.attr(root, "AXFocusedWindow") or (self.attr(root, "AXWindows") or [None])[0]
        if win is None:
            return f"{app.localizedName()} has no open window."

        self.cache.clear()
        self.cache_app = app.localizedName()
        q = _norm(query or "")
        lines: list[str] = []
        queue = [(win, 0)]
        visited = 0
        deadline = time.time() + 4.0
        while queue and len(lines) < limit and visited < 6000 and time.time() < deadline:
            el, depth = queue.pop(0)
            visited += 1
            role = self.attr(el, "AXRole") or ""
            if role in INTERACTIVE:
                parts: list[str] = []
                for x in (self.attr(el, "AXTitle"), self.attr(el, "AXDescription"),
                          self.attr(el, "AXPlaceholderValue"), self.attr(el, "AXHelp")):
                    x = " ".join(str(x).split()) if x else ""
                    if x and not any(x in p for p in parts):
                        parts.append(x)
                label = " | ".join(parts)
                secure = self.attr(el, "AXSubrole") == "AXSecureTextField"
                value = None if secure else self.attr(el, "AXValue")  # never read password fields
                value = str(value)[:80] if value not in (None, "") else ""
                if secure:
                    label = (label + " (password field)").strip()
                if role == "AXStaticText":
                    label, value = (value or label), ""
                geo = self.point(el)
                visible = geo is not None and geo[2] > 1 and geo[3] > 1
                if (label or value or role in TEXT_ROLES) and visible and (not q or q in _norm(f"{label} {value}")):
                    i = len(self.cache) + 1
                    self.cache[i] = (el, label)
                    if role == "AXStaticText":
                        lines.append(f"[{i}] text {label[:100]!r}")
                    else:
                        lines.append(f"[{i}] {role[2:].lower()} {label[:80]!r}" + (f" value={value!r}" if value else ""))
            if depth < 30:
                for child in self.attr(el, "AXChildren") or []:
                    queue.append((child, depth + 1))
        title = self.attr(win, "AXTitle") or ""
        head = f"App: {app.localizedName()}  Window: {title!r}  ({len(lines)} elements"
        head += f" matching {query!r})" if q else ")"
        if not lines:
            head += "\nNo matching elements. Try without query, try list_menus, or the content may need the screen."
        return head + "\n" + "\n".join(lines)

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

    def _el(self, i: int):
        if i not in self.cache:
            raise ValueError(f"no element [{i}] in the latest UI list; use an id from the newest list or call get_ui")
        el, label = self.cache[i]
        # re-check right before acting: refuse if the element vanished or now shows something else
        if self.attr(el, "AXRole") is None:
            raise ValueError(f"element [{i}] {label!r} is gone (UI changed); use the newest UI list")
        now = " | ".join(" ".join(str(x).split()) for x in (self.attr(el, "AXTitle"), self.attr(el, "AXDescription")) if x)
        if now and label and now.split(" | ")[0] not in label:
            raise ValueError(f"element [{i}] changed from {label!r} to {now!r}; use the newest UI list")
        return el

    def rect(self, i: int) -> tuple[float, float, float, float] | None:
        return self.point(self._el(i))

    def press(self, i: int) -> str:
        geo = self.rect(i)
        if geo:
            fx.box(*geo, label=self.label_of(i)[:40], secs=1.2, color="green")
        if self.AS.AXUIElementPerformAction(self._el(i), "AXPress") == 0:
            if geo:
                fx.click(geo[0] + geo[2] / 2, geo[1] + geo[3] / 2, color="green")
            return f"pressed [{i}] {self.label_of(i)!r}"
        return self.click(i)

    def highlight(self, i: int, note: str | None, seconds: float, color: str) -> str:
        geo = self.rect(i)
        if geo is None:
            raise ValueError(f"element [{i}] has no position on screen")
        fx.box(*geo, label=(note or self.label_of(i))[:60], secs=seconds, color=color)
        return f"highlighted [{i}] {self.label_of(i)!r} for {seconds:.0f}s"

    def click(self, i: int) -> str:
        import pyautogui
        geo = self.point(self._el(i))
        if geo is None:
            raise ValueError(f"element [{i}] has no position")
        x, y, w, h = geo
        fx.glide(x + w / 2, y + h / 2)
        pyautogui.click()
        fx.click(x + w / 2, y + h / 2)
        return f"clicked [{i}] at ({x + w / 2:.0f}, {y + h / 2:.0f})"

    def fill(self, i: int, text: str, submit: bool) -> str:
        import pyautogui
        self.AS.AXUIElementSetAttributeValue(self._el(i), "AXFocused", True)
        self.click(i)
        time.sleep(0.1)
        pyautogui.hotkey("command", "a")
        type_text(text)
        if submit:
            pyautogui.press("enter")
        return f"filled [{i}] with {text!r}" + (" and pressed Return" if submit else "")

    # ---- menu bar -------------------------------------------------------- #

    def _menu_bar(self, app_name: str | None):
        app = self.app_for(app_name)
        if app is None:
            raise ValueError(f"No running app matching {app_name!r}. Running: {', '.join(self.running_apps())}")
        root = self.AS.AXUIElementCreateApplication(app.processIdentifier())
        bar = self.attr(root, "AXMenuBar")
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

