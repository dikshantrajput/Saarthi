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
            return "Open a Gmail draft"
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
    else:
        s = f"Run {name.replace('_', ' ')}"
    return as_question(s)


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
