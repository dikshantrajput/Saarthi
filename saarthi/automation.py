"""Apple Events permission ("Automation"): may Saarthi script an app, and what to do when it may not.

macOS asks once per app the first time Saarthi sends it an Apple Event (AppleScript), and remembers
the answer for Saarthi's signature. There is no blanket grant (only MDM profiles can pre-approve),
so the Mac app's Setup asks for every scriptable app in one sitting, and mid-task:

- before a script runs, state() says whether it would show a prompt (without showing it), so a
  task from the phone can offer to switch to Screen control while the Mac waits for a click
- after a script fails with -1743 (refused), denied_app() names the app, the planner is told to use a
  route that needs no scripting, and the person gets the app's name and the System Settings pane

AEDeterminePermissionToAutomateTarget is called through ctypes (CoreServices). From the engine, a
child process of Saarthi.app, macOS answers for Saarthi: the app that started it.
"""

from __future__ import annotations

import ctypes
import re

AUTOMATION_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"
ACCESSIBILITY_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
SCREEN_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
CALENDAR_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars"

# The apps Saarthi scripts, as the Mac app's Setup lists them (same order).
BUNDLE_IDS = {
    "Calendar": "com.apple.iCal", "Mail": "com.apple.mail", "Google Chrome": "com.google.Chrome",
    "Safari": "com.apple.Safari", "Finder": "com.apple.finder", "Music": "com.apple.Music",
    "Notes": "com.apple.Notes", "Reminders": "com.apple.reminders", "System Events": "com.apple.systemevents",
    "Spotify": "com.spotify.client",
}
_ALIASES = {"chrome": "Google Chrome", "ical": "Calendar", "itunes": "Music"}

NO_ERR, NOT_PERMITTED, WOULD_ASK, NOT_RUNNING = 0, -1743, -1744, -600
_TELL = re.compile(r'\btell\s+application\s+(?:id\s+)?"([^"]+)"', re.I)
_DENIED = re.compile(r"-1743\b|not authori[sz]ed to send apple events", re.I)


def apps_in(script: str) -> list[str]:
    """The apps a script talks to, in order, without repeats."""
    out: list[str] = []
    for name in _TELL.findall(script or ""):
        name = canonical(name)
        if name not in out:
            out.append(name)
    return out


def canonical(name: str) -> str:
    n = (name or "").strip()
    for known in BUNDLE_IDS:
        if n.lower() == known.lower() or BUNDLE_IDS[known] == n:
            return known
    return _ALIASES.get(n.lower(), n)


def is_denied(output: str) -> bool:
    return bool(_DENIED.search(output or ""))


def denied_app(script: str, output: str) -> str | None:
    """The app that refused, when a script failed with -1743. "System Events" wins only when it's
    the only app named: it is the one most often refused (keystrokes, UI scripting)."""
    if not is_denied(output):
        return None
    m = re.search(r"\b(?:not allowed to send keystrokes|System Events got an error)", output or "", re.I)
    if m:
        return "System Events"
    m = re.search(r'([A-Z][\w .]+?) got an error: Not authori[sz]ed', output or "")
    if m:
        return canonical(m.group(1))
    apps = apps_in(script)
    return apps[0] if apps else "an app"


def denied_message(app: str) -> str:
    """What the planner hears after -1743: it must change route, not retry."""
    return (f"macOS refused Saarthi permission to control {app} with AppleScript (-1743). Don't script "
            f"{app} again in this task. Use a route that needs no scripting: open_app, get_ui, press, fill, "
            f"press_menu, key, type_text, run_shell (open, shell tools) or the calendar tool.")


def person_message(app: str) -> str:
    """What the person sees: which app, and where to allow it."""
    return (f"Saarthi needs permission to control {app}. Allow it in System Settings > Privacy & Security > "
            f"Automation > Saarthi > {app}, or use Screen control, which needs no app permissions.")


# ---- the check, without a prompt ----------------------------------------------------------------- #

def _fourcc(s: str) -> int:
    return int.from_bytes(s.encode("ascii"), "big")


class _AEDesc(ctypes.Structure):
    _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]


_cs = None


def _coreservices():
    global _cs
    if _cs is None:
        _cs = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreServices.framework/CoreServices")
        _cs.AECreateDesc.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_long, ctypes.POINTER(_AEDesc)]
        _cs.AECreateDesc.restype = ctypes.c_int16
        _cs.AEDisposeDesc.argtypes = [ctypes.POINTER(_AEDesc)]
        _cs.AEDeterminePermissionToAutomateTarget.argtypes = [ctypes.POINTER(_AEDesc), ctypes.c_uint32,
                                                              ctypes.c_uint32, ctypes.c_bool]
        _cs.AEDeterminePermissionToAutomateTarget.restype = ctypes.c_int32
    return _cs


def status_code(bundle_id: str, ask: bool = False) -> int:
    """AEDeterminePermissionToAutomateTarget for one app: 0 allowed, -1743 refused, -1744 would ask,
    -600 not running (macOS can only tell for a running app)."""
    cs = _coreservices()
    data = bundle_id.encode()
    desc = _AEDesc()
    err = cs.AECreateDesc(_fourcc("bund"), data, len(data), ctypes.byref(desc))
    if err:
        return int(err)
    try:
        return int(cs.AEDeterminePermissionToAutomateTarget(ctypes.byref(desc), _fourcc("****"), _fourcc("****"), ask))
    finally:
        cs.AEDisposeDesc(ctypes.byref(desc))


def state(app: str, checker=None) -> str:
    """'allowed' | 'denied' | 'ask' (a prompt would show) | 'unknown' (not running, not a known app,
    or the check failed). Never shows a prompt. checker: (bundle_id) -> code, for tests."""
    bid = BUNDLE_IDS.get(canonical(app))
    if bid is None:
        return "unknown"
    try:
        code = (checker or status_code)(bid)
    except Exception:
        return "unknown"
    return {NO_ERR: "allowed", NOT_PERMITTED: "denied", WOULD_ASK: "ask"}.get(code, "unknown")
