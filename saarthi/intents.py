"""Plain-language approval questions: "Send an email to Rahul with report.pdf attached?"

A confirm event's label is a raw tool call (run_applescript(script="tell application ...")), which
nobody can approve by ear. Every confirm also carries a short sentence from here:
- the planner writes it for the calls templates can't describe (shell, AppleScript, clicks, keys):
  the `intent` argument of those tools in tools.py
- every other call, and old recipes saved without an intent, get a template
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

MAX_CHARS = 140


def as_question(text: str) -> str:
    """One line, at most MAX_CHARS, ending in a question mark."""
    s = re.sub(r"\s+", " ", text or "").strip().rstrip(".!")
    if not s:
        return ""
    if len(s) > MAX_CHARS - 1:  # leave room for the question mark
        s = s[: MAX_CHARS - 2].rstrip() + "…"
    s = s[0].upper() + s[1:]
    return s if s.endswith("?") else s + "?"


def _q(s: str, n: int = 40) -> str:
    """A short quote of user-visible text."""
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return f"“{s[:n]}…”" if len(s) > n else f"“{s}”"


def _app_in_script(script: str) -> str | None:
    m = re.search(r'tell\s+application\s+"([^"]+)"', script or "", re.I)
    return m.group(1) if m else None


def _url_intent(url: str) -> str:
    u = (url or "").strip()
    p = urlparse(u)
    scheme = p.scheme.lower()
    if scheme == "mailto":
        return f"Start an email to {unquote(p.path) or 'someone'}"
    if scheme == "x-apple.systempreferences":
        return "Open System Settings"
    if scheme in ("http", "https"):
        host = p.netloc.removeprefix("www.")
        if "mail.google.com" in host:
            if "view=cm" in p.query:
                return "Open a Gmail draft"
            m = re.search(r"#search/([^/]+)", u)
            if m:
                q = unquote(m.group(1)).replace("+", " ").strip()
                if q.lower() in ("is:unread", "in:inbox is:unread", "is:unread in:inbox"):
                    return "Open your unread emails in Gmail"  # said aloud, so not "is colon unread"
                return f"Search Gmail for {q}"
            return "Open Gmail"
        if "calendar.google.com" in host:
            return "Open a Google Calendar event draft"
        return f"Open {host or 'a web page'}"
    if scheme == "file":
        return f"Open the local file {unquote(p.path)}"
    if scheme == "javascript":
        return "Run JavaScript from a link"
    return f"Open a {scheme or 'link'} link" if scheme else "Open a link"


MEDIA = {"play_pause": "Play or pause what's playing", "next": "Skip to the next track",
         "previous": "Go back to the previous track"}


def describe(name: str, a: dict, label_of=None) -> str:
    """The question for one planner tool call. label_of(id) -> element label, for press/fill."""
    intent = (a.get("intent") or "").strip() if isinstance(a.get("intent"), str) else ""
    if intent:
        return as_question(intent)

    def element() -> str:
        try:
            lab = label_of(int(a.get("id", -1))) if label_of else ""
        except (TypeError, ValueError):
            lab = ""
        return _q(lab) if lab else "an element"

    app = a.get("app")
    in_app = f" in {app}" if app else ""
    if name == "run_shell":
        s = "Run a shell command"
    elif name == "run_applescript":
        target = _app_in_script(a.get("script", ""))
        s = f"Run an AppleScript that controls {target}" if target else "Run an AppleScript"
    elif name == "run_shortcut":
        s = f"Run the shortcut {_q(a.get('name', ''))}"
    elif name == "open_app":
        s = f"Open {a.get('name') or 'an app'}"
    elif name == "open_url":
        s = _url_intent(a.get("url", ""))
        if a.get("browser"):
            s += f" in {a['browser']}"
    elif name == "press_menu":
        s = f"Choose {a.get('path', '')}{in_app}"
    elif name == "press":
        s = f"Press {element()}"
    elif name == "fill":
        s = f"Type {_q(a.get('text', ''))} into {element()}" + (" and press Return" if a.get("submit") else "")
    elif name == "key":
        s = f"Press {a.get('combo', 'a key')}"
    elif name == "type_text":
        s = f"Type {_q(a.get('text', ''))}"
    elif name == "media_key":
        s = MEDIA.get(a.get("key", ""), "Press a media key")
    elif name == "highlight":
        s = "Highlight something on the screen"
    elif name == "look":
        s = "Look at the screen"
    elif name == "click_at":
        s = "Click on the screen"
    elif name == "calendar":
        s = _calendar_intent(a)
    elif name == "reveal":
        s = f"Show it in {a.get('app') or REVEAL_APP.get(a.get('what') or '', 'the app')}"
    else:
        s = f"Run {name.replace('_', ' ')}"
    return as_question(s)


REVEAL_APP = {"event": "Calendar", "day": "Calendar", "file": "Finder", "note": "Notes", "reminder": "Reminders",
              "mail_draft": "Mail"}


def _calendar_intent(a: dict) -> str:
    action = a.get("action") or ""
    title = _q(a.get("title") or "an event")
    start = str(a.get("start") or "").replace("T", " at ")
    if action == "create":
        return f"Add {title} to your calendar" + (f" on {start}" if start else "")
    if action == "move":
        return f"Move the event to {start}" if start else "Move the event"
    if action == "delete":
        return "Delete the event from your calendar"
    if action == "show":
        return "Show it in Calendar"
    return "Check your calendar"


def describe_screen(name: str, inp: dict) -> str:
    """The question for one screen-route (computer use) action."""
    xy = inp.get("coordinate")
    at = f" at {xy[0]}, {xy[1]}" if isinstance(xy, (list, tuple)) and len(xy) == 2 else ""
    if name in ("click", "left_click"):
        button = inp.get("button")
        s = f"{'Right-click' if button == 'right' else 'Click'} on the screen{at}"
    elif name == "right_click":
        s = f"Right-click on the screen{at}"
    elif name in ("double_click", "triple_click"):
        s = f"{'Double' if name == 'double_click' else 'Triple'}-click on the screen{at}"
    elif name in ("type",):
        s = f"Type {_q(inp.get('text', ''))}"
    elif name in ("keypress", "key"):
        keys = inp.get("keys") or inp.get("text") or ""
        s = f"Press {'+'.join(keys) if isinstance(keys, list) else keys}"
    elif name == "scroll":
        s = "Scroll the screen"
    elif name in ("drag", "left_click_drag"):
        s = "Drag on the screen"
    elif name in ("move", "mouse_move"):
        s = "Move the mouse"
    else:
        s = f"Do a screen action ({name.replace('_', ' ')})"
    return as_question(s)


# ---- where a step happens, for the narrator: "Gmail's taking a moment to load" ---------- #

SITES = {"mail.google.com": "Gmail", "calendar.google.com": "Google Calendar", "docs.google.com": "Google Docs",
         "drive.google.com": "Google Drive", "web.whatsapp.com": "WhatsApp", "youtube.com": "YouTube",
         "m.youtube.com": "YouTube", "github.com": "GitHub", "outlook.live.com": "Outlook",
         "outlook.office.com": "Outlook"}


def place_of(name: str, a: dict) -> str | None:
    """The app or site a planner call works in, when it says: Gmail, Notes, Safari. None if unknown."""
    if name == "open_app":
        return a.get("name") or None
    if name == "open_url":
        p = urlparse((a.get("url") or "").strip())
        if p.scheme in ("http", "https"):
            host = p.netloc.lower().removeprefix("www.")
            return SITES.get(host, host or None)
        if p.scheme == "x-apple.systempreferences":
            return "System Settings"
        return a.get("browser") or None
    if name == "run_applescript":
        return _app_in_script(a.get("script", ""))
    if name == "run_shortcut":
        return "Shortcuts"
    if name == "calendar":
        return "Calendar"
    if name == "reveal":
        return a.get("app") or REVEAL_APP.get(a.get("what") or "") or None
    return a.get("app") or None


# ---- the same step as progress, for a timeline: "Opening your unread emails" ----------------- #

VERBS = set("""open send read run press type choose move find start play skip go highlight make create delete
check search close set turn save copy add reply write get show click select switch mute unmute pause resume
stop change rename empty archive mark download upload install quit launch look list fill enter paste scroll
draft compose attach share schedule book call join lock unlock sign log put take use edit update remove clear
connect disconnect enable disable raise lower increase decrease toggle focus return accept decline sort filter
count summarize print export import convert zoom expand collapse hide minimize maximize restart refresh reload
navigate visit watch listen note remind answer pick apply confirm cancel approve reject control""".split())
_DOUBLE = {"run", "stop", "get", "set", "put", "shut", "skip", "plan", "tap", "drop", "pin", "begin", "log", "sign"}


def _gerund(verb: str) -> str:
    low = verb.lower()
    if low == "sign":
        g = "signing"
    elif low == "log":
        g = "logging"
    elif low in _DOUBLE:
        g = low + low[-1] + "ing"
    elif low.endswith("ie"):
        g = low[:-2] + "ying"
    elif low.endswith("e") and not low.endswith(("ee", "ye", "oe")):
        g = low[:-1] + "ing"
    else:
        g = low + "ing"
    return g.capitalize() if verb[:1].isupper() else g


def progressive(sentence: str) -> str:
    """'Open your unread emails?' -> 'Opening your unread emails'. Unknown first words stay as they are."""
    s = re.sub(r"\s+", " ", sentence or "").strip().rstrip("?.!")
    first, _, rest = s.partition(" ")
    if first.lower() in VERBS:
        s = _gerund(first) + (" " + rest if rest else "")
    return s


def progress(name: str, a: dict, label_of=None) -> str:
    """One planner tool call as a step in plain words. Uses the planner's own `intent` when it
    wrote one ("Read the first email" -> "Reading the first email"), templates otherwise."""
    if name == "read_text":
        return f"Reading the text in {a.get('app') or 'the front window'}"
    if name == "find_files":
        return f"Searching your files for {_q(a.get('query', ''))}"
    if name == "use_screen":
        return "Switching to screenshots"
    if name == "look":
        return "Looking at the screen"
    if name == "calendar" and a.get("action") == "find":
        return "Checking your calendar"
    return progressive(describe(name, a, label_of))
