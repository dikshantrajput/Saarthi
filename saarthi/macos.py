"""Small macOS helpers: shell, AppleScript, opening apps/URLs, and read-only lookups
(AppleScript dictionaries, Shortcuts, Spotlight file search)."""

from __future__ import annotations

import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

HOME = str(Path.home())

BROWSERS = {"safari": "Safari", "chrome": "Google Chrome", "google chrome": "Google Chrome",
            "firefox": "Firefox", "arc": "Arc", "brave": "Brave Browser", "edge": "Microsoft Edge"}

SEARCH_URLS = {
    "google": "https://www.google.com/search?q={}",
    "youtube": "https://www.youtube.com/results?search_query={}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={}",
    "amazon": "https://www.amazon.in/s?k={}",
    "maps": "https://maps.google.com/?q={}",
}


def norm(s: str) -> str:
    """Lowercase, collapse whitespace, '…' -> '...' (for loose label matching)."""
    return re.sub(r"\s+", " ", (s or "").replace("…", "...")).strip().lower()


def sh(cmd: list[str], timeout: float = 30, cwd: str | None = None) -> tuple[bool, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout}s"
    except FileNotFoundError as e:
        return False, str(e)
    return p.returncode == 0, (p.stdout + p.stderr).strip()


def osascript(script: str, timeout: float = 30) -> tuple[bool, str]:
    return sh(["osascript", "-e", script], timeout)


def as_str(s: str) -> str:
    """Quote a value for safe use inside an AppleScript string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def open_app(name: str) -> tuple[bool, str]:
    ok, out = sh(["open", "-a", name])
    return ok, (f"opened {name}" if ok else out or f"could not open {name}")


def normalize_url(url: str) -> str:
    url = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
        url = "https://" + url
    return url


def open_url(url: str, browser: str | None = None) -> tuple[bool, str]:
    url = normalize_url(url)
    cmd = ["open", url] if not browser else ["open", "-a", BROWSERS.get(browser.lower(), browser), url]
    ok, out = sh(cmd)
    return ok, (f"opened {url}" + (f" in {browser}" if browser else "") if ok else out)


def frontmost_app() -> str:
    try:
        from AppKit import NSWorkspace
        a = NSWorkspace.sharedWorkspace().frontmostApplication()
        return a.localizedName() if a else ""
    except Exception:
        return ""


def app_running(name: str) -> bool:
    return sh(["pgrep", "-xq", name])[0]


def app_dictionary(app_name: str, query: str | None, cap: int = 6000) -> str:
    """Summarize an app's AppleScript dictionary (sdef) so scripts use real commands."""
    from AppKit import NSWorkspace
    path = NSWorkspace.sharedWorkspace().fullPathForApplication_(app_name)
    if not path:
        return f"App {app_name!r} not found."
    ok, xml = sh(["sdef", path], timeout=20)
    if not ok or not xml.strip().startswith("<"):
        return f"{app_name} has no AppleScript dictionary (not scriptable). Use menus, get_ui, or the screen."
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        return f"Could not parse {app_name}'s dictionary: {e}"
    q = norm(query or "")
    out: list[str] = []
    for suite in root.iter("suite"):
        rows = []
        for cmd in suite.findall("command"):
            params = [p.get("name") for p in cmd.findall("parameter") if p.get("name")]
            text = f"  command {cmd.get('name')}" + (f" ({', '.join(params)})" if params else "") + \
                   f" - {(cmd.get('description') or '')[:90]}"
            if not q or q in norm(text):
                rows.append(text)
        for cls in suite.findall("class"):
            props = [p.get("name") for p in cls.findall("property") if p.get("name")]
            elems = [e.get("type") for e in cls.findall("element") if e.get("type")]
            text = f"  class {cls.get('name')}: props {', '.join(props[:15])}" + \
                   (f"; contains {', '.join(elems[:8])}" if elems else "")
            if not q or q in norm(text):
                rows.append(text)
        if rows:
            out.append(f"Suite {suite.get('name')}:")
            out.extend(rows)
    text = "\n".join(out) or f"No dictionary entries matching {query!r}."
    if len(text) > cap:
        text = text[:cap] + "\n... (truncated; call again with a query to narrow it)"
    return f"AppleScript dictionary of {app_name}:\n{text}"


def list_shortcuts() -> str:
    ok, out = sh(["shortcuts", "list"], timeout=20)
    if not ok:
        return f"Could not list Shortcuts: {out}"
    names = [n for n in out.splitlines() if n.strip()]
    if not names:
        return "The user has no Shortcuts. Use another route."
    return f"{len(names)} Shortcuts:\n" + "\n".join(names[:200])


def find_files(query: str) -> str:
    ok, out = sh(["mdfind", "-onlyin", HOME, "-name", query], timeout=20)
    if not ok:
        return f"Search failed: {out}"
    noise = re.compile(r"/(Library|node_modules|vendor|\.git|\.venv|venv|site-packages|[^/]*cache[^/]*)/", re.I)
    hits = [h for h in out.splitlines() if h.strip() and not noise.search(h)][:30]
    return "\n".join(hits) if hits else f"No files named like {query!r} in your home folder."


def screen_locked() -> bool:
    """True while the login window / lock screen is up (clicks and screenshots can't reach apps)."""
    try:
        import Quartz
        d = Quartz.CGSessionCopyCurrentDictionary() or {}
        return bool(d.get("CGSSessionScreenIsLocked")) or d.get("kCGSSessionOnConsoleKey") is False
    except Exception:
        return False


# NX_KEYTYPE_* codes of the keyboard's media keys
_MEDIA_KEYS = {"play_pause": 16, "next": 17, "previous": 18}


def media_key(which: str) -> tuple[bool, str]:
    """Press a hardware media key (play/pause, next, previous). It reaches whatever macOS
    considers "now playing": a YouTube tab in Chrome or Safari, Spotify, Music, etc.
    play_pause toggles, so it can also start playback if nothing was playing."""
    code = _MEDIA_KEYS.get(which)
    if code is None:
        return False, f"unknown media key {which!r} (use play_pause, next or previous)"
    import Quartz
    from AppKit import NSEvent
    for flags in (0xA00, 0xB00):  # key down, key up
        ev = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), flags, 0, 0, None, 8, (code << 16) | flags, -1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev.CGEvent())
    return True, f"pressed the {which.replace('_', '/')} media key"
