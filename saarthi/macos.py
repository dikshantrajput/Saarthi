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
    """Files and folders whose name contains query, through Spotlight: no folder-permission prompts."""
    ok, out = sh(["mdfind", "-onlyin", HOME, "-name", query], timeout=20)
    if not ok:
        return f"Search failed: {out}"
    noise = re.compile(r"/(Library|node_modules|vendor|\.git|\.venv|venv|site-packages|[^/]*cache[^/]*)/", re.I)
    # mdfind logs to stderr ("... [UserQueryParser] Loading keywords ..."): only paths are hits
    hits = [h for h in out.splitlines() if h.startswith("/") and not noise.search(h)]
    hits.sort(key=lambda h: (h.count("/"), h.lower()))  # the folder itself before what's inside it
    return "\n".join(hits[:30]) if hits else f"Nothing named like {query!r} in your home folder."


# Commands that walk a whole folder tree. Pointed at the home folder, they open Desktop, Documents,
# Downloads, Pictures, Music, Movies, iCloud Drive and other apps' data one after another, and macOS
# asks the person about each one: a storm of permission prompts for a simple "where is my X folder".
_TREE_WALKERS = {"find", "du", "tree", "grep", "egrep", "fgrep", "rg", "ag", "ack", "fd", "ls"}
_SEPARATORS = re.compile(r"\s*(?:&&|\|\||[;|\n&])\s*")
HOME_SCAN_MESSAGE = (
    "Not run: that walks your whole home folder, and macOS would ask for permission for every protected "
    "folder in it (Desktop, Documents, Downloads, ...). To locate a file or folder by name, use find_files "
    "(Spotlight, no prompts), then work inside the one folder it finds.")


def _scan_root(arg: str, cwd: str) -> str:
    """The folder a path argument makes a command walk, with ~, $HOME and . resolved."""
    a = arg.rstrip("/") if arg not in ("/",) else arg
    if a == "*" or a.endswith("/*"):   # * or ~/*: every folder in it
        a = a[:-2] if a != "*" else "."
    for h in ("${HOME}", "$HOME", "~"):
        if a == h or a.startswith(h + "/"):
            a = HOME + a[len(h):]
            break
    if not a.startswith("/"):
        a = cwd + "/" + a if a not in (".", "") else cwd
    parts: list[str] = []
    for p in a.split("/"):
        if p in ("", "."):
            continue
        if p == "..":
            parts and parts.pop()
        else:
            parts.append(p)
    return "/" + "/".join(parts)


def _too_wide(path: str) -> bool:
    return path in (HOME, HOME + "/Library", "/", "/Users") or path == "/System/Volumes/Data" + HOME


def home_scan(command: str) -> bool:
    """True when a shell command would walk the whole home folder (find ~, du -sh ~/*, grep -r x ~,
    ls -R ~, a bare find in the home folder...). Listing the home folder itself (ls ~, find ~ -maxdepth 1)
    and walking one folder inside it (find ~/Projects -name x) are fine: they open nothing protected
    unless the person asked for that folder."""
    import shlex
    cwd = HOME
    for seg in _SEPARATORS.split(command):
        try:
            words = shlex.split(seg, comments=True)
        except ValueError:
            words = seg.split()
        while words and (words[0] in ("sudo", "command", "nice", "time", "env", "xargs") or "=" in words[0]):
            words = words[1:]
        if not words:
            continue
        cmd, args = words[0].rsplit("/", 1)[-1], words[1:]
        if cmd == "cd":
            cwd = _scan_root(args[0] if args else "~", cwd)
            continue
        if cmd not in _TREE_WALKERS:
            continue
        opts = [w for w in args if w.startswith("-")]
        if cmd == "find":
            paths = []
            for w in args:
                if w.startswith("-") or w in ("(", "!"):
                    break
                paths.append(w)
            depth = next((args[i + 1] for i, w in enumerate(args[:-1]) if w in ("-maxdepth", "-depth")), None)
            if depth is not None and depth.isdigit() and int(depth) <= 1:
                continue
        else:
            values = [w for w in args if not w.startswith("-")]
            if cmd == "ls":
                if not any("R" in o for o in opts if not o.startswith("--")) and "--recursive" not in opts:
                    if not any(v.endswith("/*") and _too_wide(_scan_root(v, cwd)) for v in values):
                        continue
                paths = values
            elif cmd == "tree":
                if "-L" in opts and "1" in values:
                    continue
                paths = values
            elif cmd in ("grep", "egrep", "fgrep"):
                if not any(o in ("--recursive", "--dereference-recursive") or
                           (not o.startswith("--") and ("r" in o or "R" in o)) for o in opts):
                    continue
                pattern_given = any(o in ("-e", "-f") or o.startswith("--regexp") for o in opts)
                paths = values if pattern_given else values[1:]
            elif cmd in ("rg", "ag", "ack"):
                paths = values[1:]
            else:  # du, fd
                paths = values[1:] if cmd == "fd" else values
        if not paths:
            paths = ["."]
        if any(_too_wide(_scan_root(p, cwd)) for p in paths):
            return True
    return False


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
