"""Route 1: fixed phrases handled with no AI.

Matching is pure: match_rule() returns what would run without running it,
so --dry-run and the tests never touch the Mac.

People talk to it casually ("Hey Sathi, can you help me with a few things like open a browser and
search for Magnus Carlsen"), so the polite words around a command are dropped before matching
(clean_command). The original text stays in the logs.

Each rule has a label for the log ("set volume to 100") and a few short lines to say when it
worked ("Turned it all the way up."): about what the person wanted, never the app or the menu.
"""

from __future__ import annotations

import random
import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field

from saarthi.macos import (
    BROWSERS,
    SEARCH_URLS,
    app_running,
    as_str,
    frontmost_app,
    media_key,
    normalize_url,
    open_app,
    open_url,
    osascript,
    sh,
)


@dataclass
class Rule:
    label: str                                         # for the log: what runs
    run: Callable[[], tuple[bool, str]] = field(repr=False)
    fallthrough_on_fail: bool = False  # e.g. unknown app name -> let the AI try
    lines: tuple[str, ...] = ()        # said when it worked; one is picked, so it doesn't sound canned
    # What it does, as data, for "again", "a little more", "undo" (adjust). {"kind": ...}; a volume
    # change also keeps "prev", the level before it ran.
    action: dict | None = None

    def spoken(self, ok: bool, msg: str = "", rng: random.Random | None = None) -> str:
        """The line to say for this result. Empty when it failed (the error explains that)."""
        if not ok:
            return ""
        if "isn't playing" in (msg or ""):
            return "Nothing's playing."
        return (rng or random).choice(self.lines) if self.lines else "Done."


# ---- the polite words around a command ------------------------------------------------------ #

_NAMES = r"(?:saarthi|saathi|sathi|sarthi|sarathi|saarathi|saarti|सारथी)"
_LEAD = [re.compile(p, re.I) for p in (
    r"^(?:hey|hi|hello|ok|okay|yo|oye)\b",
    r"^" + _NAMES + r"\b",
    r"^(?:can|could|would|will)\s+you(?:\s+please)?\b",
    r"^(?:please|pls|plz|kindly|just)\b",
    r"^i\s+(?:want|need|would\s+like|'d\s+like)\s+you\s+to\b",
    r"^(?:go\s+ahead\s+and)\b",
    r"^help\s+me\s+(?:in|with|on)\s+(?:a\s+)?(?:few|couple(?:\s+of)?|some|several|two|three|2|3)\s+things?"
    r"(?:\s+(?:like|first|now))?\b",
    r"^help\s+me(?:\s+to)?\b(?=\s+\w)",
)]
_TRAIL = [re.compile(p, re.I) for p in (
    r"\b(?:please|pls|plz)$",
    r"\bfor\s+me$",
    r"\b(?:thanks|thank\s+you(?:\s+so\s+much)?|thx|ty)$",
    r"\b" + _NAMES + r"$",
)]
_SEP = re.compile(r"^[\s,.:;!?-]+|[\s,.:;!?-]+$")
_MANY_THINGS = re.compile(r"\b(?:a\s+)?(?:few|couple(?:\s+of)?|some|several|two|three|2|3|many)\s+things\b", re.I)


def clean_command(task: str) -> str:
    """The command without the polite words around it: "Hey Sathi, can you please open Safari
    for me, thanks" -> "open Safari". Keeps the casing of what's left."""
    s = " ".join((task or "").split())
    while True:
        before = s
        s = _SEP.sub("", s)
        for rx in _LEAD:
            s = rx.sub("", s, count=1)
            s = _SEP.sub("", s)
        for rx in _TRAIL:
            s = rx.sub("", s, count=1)
            s = _SEP.sub("", s)
        if s == before:
            return s


def asked_for_several(task: str) -> bool:
    """The person said they have a few things ("help me with a few things like ..."): after the
    first one, ask what's next instead of going quiet."""
    return bool(_MANY_THINGS.search(task or ""))


# ---- lines to say -------------------------------------------------------------------------- #

def _volume_lines(n: int) -> tuple[str, ...]:
    if n >= 100:
        return ("Turned it all the way up.", "All the way up.", "Volume's maxed out.")
    if n == 0:
        return ("Volume's all the way down.", "Turned it all the way down.")
    return (f"Volume's at {n}.", f"Set it to {n}.", f"Okay, {n}.")


_MEDIA_LINES = {"play": ("Playing.", "Back on.", "Here it goes."), "pause": ("Paused.", "Paused it."),
                "play_pause": ("Done.", "Okay."), "next": ("Next one.", "Skipped."),
                "previous": ("Going back one.", "Back one.")}


def _search_lines(q: str) -> tuple[str, ...]:
    return (f"Here's {q}.", f"Here you go: {q}.", f"Here are results for {q}.")


_BROWSER_RE = r"(?:\s+(?:in|on|using)\s+(?P<browser>safari|google chrome|chrome|firefox|arc|brave|edge))?"

LOCK = {"lock screen", "lock the screen", "lock my screen", "lock my mac", "lock mac", "lock computer",
        "lock the computer"}
DISPLAY_SLEEP = {"sleep display", "display sleep", "turn off display", "turn off the display",
                 "turn off screen", "turn off the screen", "display off", "screen off"}
# odd media phrasings the regex below doesn't cover
MEDIA_EXTRA = {"play pause": "play_pause", "play/pause": "play_pause", "toggle music": "play_pause",
               "last song": "previous", "go back a song": "previous"}
_MEDIA_VERBS = {"play": "play", "resume": "play", "unpause": "play", "continue": "play",
                "pause": "pause", "stop": "pause", "toggle": "play_pause",
                "skip": "next", "next": "next", "previous": "previous", "prev": "previous"}
_MEDIA_RE = re.compile(
    r"^(?:please\s+)?(?P<verb>play|resume|unpause|continue|pause|stop|toggle|skip|next|previous|prev)"
    r"(?P<what>(?:\s+(?:the|my|this|current|that|playing|youtube|yt|spotify|apple|music|song|track|"
    r"video|audio|media|playback))*)$")
_NOT_APP_WORDS = {"and", "then", "with", "file", "files", "folder", "document", "my", "that", "which",
                  "it", "this", "a", "an", "to", "from", "for", "of", "last", "latest", "yesterday", "email"}


def _player_state(app: str) -> str:
    ok, out = osascript(f"tell application {as_str(app)} to player state as string", timeout=5)
    return out.strip() if ok else ""


def _media(cmd: str, target: str | None = None) -> tuple[bool, str]:
    """cmd: play | pause | play_pause | next | previous.
    target: "Spotify" / "Music" (named in the task), "browser" (YouTube etc.), or None (whatever plays).
    Spotify and Music are driven by AppleScript, which knows their state; anything else
    (a YouTube tab) gets the keyboard's media key, which toggles."""
    apps = [] if target == "browser" else [target] if target else ["Spotify", "Music"]
    running = [a for a in apps if app_running(a)]
    playing = [a for a in running if _player_state(a) == "playing"]
    script = {"play": "play", "pause": "pause", "play_pause": "playpause",
              "next": "next track", "previous": "previous track"}[cmd]
    if cmd == "pause":
        if playing:
            for a in playing:
                osascript(f"tell application {as_str(a)} to pause")
            return True, f"paused {', '.join(playing)}"
        if target in ("Spotify", "Music"):
            return True, f"{target} isn't playing"
    elif cmd == "play" and running and target != "browser":
        app = running[0]
        ok, out = osascript(f"tell application {as_str(app)} to play")
        return ok, (f"{app}: play" if ok else out)
    elif cmd != "play" and playing:
        ok, out = osascript(f"tell application {as_str(playing[0])} to {script}")
        return ok, (f"{playing[0]}: {script}" if ok else out)
    return media_key("play_pause" if cmd in ("play", "pause") else cmd)


def _media_rule(low: str) -> Rule | None:
    if low in MEDIA_EXTRA:
        cmd, words = MEDIA_EXTRA[low], ""
    else:
        m = _MEDIA_RE.match(low)
        if not m:
            return None
        cmd, words = _MEDIA_VERBS[m["verb"]], m["what"]
    target = ("Spotify" if "spotify" in words else "Music" if "apple music" in words
              else "browser" if re.search(r"\b(youtube|yt|video)\b", words) else None)
    return _media_rule_for(cmd, target)


def _media_rule_for(cmd: str, target: str | None) -> Rule:
    where = {"Spotify": "Spotify", "Music": "Music", "browser": "browser media key"}.get(target, "whatever is playing")
    return Rule(f"media: {cmd.replace('_', '/')} ({where})", lambda: _media(cmd, target), lines=_MEDIA_LINES[cmd],
                action={"kind": "media", "cmd": cmd, "target": target})


def _new_tab(browser: str | None) -> tuple[bool, str]:
    if not browser:
        front = frontmost_app()
        browser = front if front in ("Google Chrome", "Safari") else (
            "Google Chrome" if app_running("Google Chrome") else "Safari")
    if browser == "Google Chrome":
        script = ('tell application "Google Chrome"\nactivate\n'
                  'if (count of windows) = 0 then make new window\n'
                  'make new tab at end of tabs of window 1\nend tell')
    else:
        browser = "Safari"
        script = ('tell application "Safari"\nactivate\n'
                  'if (count of windows) = 0 then make new document\n'
                  'tell window 1 to set current tab to (make new tab)\nend tell')
    ok, out = osascript(script)
    return ok, (f"new tab in {browser}" if ok else out)


def _looks_like_app_name(name: str) -> bool:
    words = name.lower().split()
    return 0 < len(words) <= 3 and not (set(words) & _NOT_APP_WORDS)


def _script_rule(label: str, script: str, done: str, lines: tuple[str, ...] = (), action: dict | None = None) -> Rule:
    return Rule(label, lambda: (osascript(script)[0], done), lines=lines, action=action)


# ---- volume and brightness: data, so "again", "a little more" and "undo" can redo them ------------ #

VOLUME_STEP = 10
BRIGHTNESS_STEP = 2      # key presses; one is 1/16 of the range


def volume_rule(value: int | None = None, delta: int | None = None) -> Rule:
    """Set the volume to value, or move it by delta. Keeps the level before ("prev") in the
    action, for "undo", and says the new level."""
    action: dict = {"kind": "volume", **({"value": value} if value is not None else {"delta": delta})}
    if value is not None:
        value = max(0, min(100, int(value)))
        action["value"] = value
        label, target = f"set volume to {value}", str(value)
    else:
        label, target = f"volume {'up' if delta >= 0 else 'down'} {abs(delta)}", f"p + ({delta})"
    rule = Rule(label, lambda: (False, ""), action=action,
                lines=_volume_lines(value) if value is not None else
                (("Turned it up.", "A bit louder.", "Louder.") if delta >= 0 else
                 ("Turned it down.", "A bit quieter.", "Quieter.")))

    def run() -> tuple[bool, str]:
        ok, out = osascript("set p to output volume of (get volume settings)\n"
                            f"set volume output volume ({target})\n"
                            "return (p as string) & \",\" & ((output volume of (get volume settings)) as string)")
        if not ok:
            return False, out
        try:
            prev, now = (int(float(x)) for x in out.strip().split(",")[:2])
        except ValueError:
            return True, f"volume {label}"
        action["prev"] = prev
        rule.lines = _volume_lines(now)
        return True, f"volume set to {now}"
    rule.run = run
    return rule


def brightness_rule(delta: int) -> Rule:
    """Screen brightness up or down by |delta| presses of the brightness keys (System Events)."""
    up = delta >= 0
    code = 144 if up else 145
    script = 'tell application "System Events"\n' + f"key code {code}\n" * abs(delta) + "end tell"
    return _script_rule(f"brightness {'up' if up else 'down'} {abs(delta)}", script,
                        f"brightness {'up' if up else 'down'}",
                        ("Brighter.", "A bit brighter.", "Turned it up.") if up else
                        ("Dimmer.", "A bit dimmer.", "Turned it down."),
                        action={"kind": "brightness", "delta": delta})


def adjust(action: dict | None, how: str) -> Rule | None:
    """The rule for "again", "more", "less" or "undo" after a rule's action, with no AI.
    None when it doesn't apply (then the planner gets the conversation instead)."""
    if not action:
        return None
    kind = action.get("kind")
    if kind == "volume":
        if how == "again":
            return volume_rule(action.get("value")) if "value" in action else volume_rule(delta=action["delta"])
        if how in ("more", "less"):
            return volume_rule(delta=VOLUME_STEP if how == "more" else -VOLUME_STEP)
        if how == "undo" and action.get("prev") is not None:
            return volume_rule(action["prev"])
        return None
    if kind == "brightness":
        d = int(action.get("delta") or BRIGHTNESS_STEP)
        return brightness_rule({"again": d, "more": BRIGHTNESS_STEP, "less": -BRIGHTNESS_STEP, "undo": -d}[how])
    if kind == "mute":
        if how in ("again", "undo"):
            on = bool(action.get("on")) == (how == "again")
            return match_rule("mute" if on else "unmute")
        return None
    if kind == "dark":
        val = action.get("value")
        if how == "again" or (how == "undo" and val == "not dark mode"):
            return _dark_rule(val)
        if how == "undo":
            return _dark_rule("false" if val == "true" else "true")
        return None
    if kind == "media":
        cmd = action.get("cmd")
        if how == "undo":
            cmd = {"next": "previous", "previous": "next", "pause": "play", "play": "pause"}.get(cmd, cmd)
        elif how != "again":
            return None
        return _media_rule_for(cmd, action.get("target"))
    if kind == "repeat" and how == "again":
        return match_rule(action.get("task") or "")
    return None


# "search for X" on its own is a web search, unless X is something on this Mac or in an account
_LOCAL = re.compile(r"^(?:my|our|the\s+my|in|on|inside|through|this|these|that|those)\b|"
                    r"\b(?:files?|folders?|documents?|docs|downloads|desktop|inbox|e-?mails?|gmail|messages?|notes|"
                    r"computer|mac|laptop|finder|drive|chats?|whatsapp|slack|calendar|photos|contacts|history|"
                    r"tabs?|bookmarks|reminders|spotlight)\b", re.I)
# "google docs" is a place, not a search
_GOOGLE_PRODUCTS = {"docs", "drive", "maps", "calendar", "chrome", "meet", "sheets", "slides", "photos",
                    "translate", "mail", "news", "keep", "classroom", "earth", "play"}
# "search for it" needs the conversation to know what "it" is: the AI's job
_VAGUE = {"it", "this", "that", "him", "her", "them", "something", "anything", "stuff", "things"}
_SEARCH_VERB = r"(?:search|google|look\s+up)"
_BROWSER_WORD = r"(?P<b>(?:web\s+)?browser|safari|google\s+chrome|chrome|firefox|arc|brave|edge)"


def _web_search(q: str, browser: str | None) -> Rule | None:
    q = q.strip().strip("\"'“”‘’").strip()
    if not q or _LOCAL.search(q) or q.lower() in _GOOGLE_PRODUCTS | _VAGUE:
        return None
    url = SEARCH_URLS["google"].format(urllib.parse.quote_plus(q))
    b = None if not browser or "browser" in browser.lower() else browser.lower()
    return Rule(f"open {url}" + (f" in {b}" if b else ""), lambda: open_url(url, b), lines=_search_lines(q))


def match_rule(task: str) -> Rule | None:
    rule = _match_rule(task)
    if rule is not None and rule.action is None:
        rule.action = {"kind": "repeat", "task": clean_command(task)}
    return rule


def _dark_rule(val: str) -> Rule:
    lines = {"true": ("Dark mode's on.", "Dark mode it is.", "Gone dark."),
             "false": ("Dark mode's off.", "Light mode it is.", "Back to light.")}.get(val, ("Switched.", "Done."))
    return _script_rule(f"dark mode -> {val}",
                        f'tell application "System Events" to tell appearance preferences to set dark mode to {val}',
                        f"dark mode {val}", lines, action={"kind": "dark", "value": val})


def _match_rule(task: str) -> Rule | None:
    t = clean_command(task).rstrip(".!").strip()
    low = t.lower()
    if len(low) != len(t):  # lower() changed the length (rare letters): no slicing by position
        t = low

    # search <site> for <query> [in <browser>]  /  search for <query> on <site>
    m = (re.match(r"^(?:search|look up|find)\s+(?P<site>google|youtube|wikipedia|amazon|maps)\s+for\s+(?P<q>.+?)"
                  + _BROWSER_RE + "$", low)
         or re.match(r"^(?:search|google|look up)\s+(?:for\s+)?(?P<q>.+?)\s+on\s+(?P<site>google|youtube|wikipedia|amazon|maps)"
                     + _BROWSER_RE + "$", low))
    if m:
        url = SEARCH_URLS[m["site"]].format(urllib.parse.quote_plus(m["q"]))
        b = m["browser"]
        q = t[m.start("q"):m.end("q")]
        return Rule(f"open {url}" + (f" in {b}" if b else ""), lambda: open_url(url, b), lines=_search_lines(q))

    # open a browser (window) and search for <query>  /  open chrome and google <query>
    m = re.match(r"^(?:open|launch|start|fire\s+up)\s+(?:up\s+)?(?:a\s+|the\s+|my\s+)?(?:new\s+)?" + _BROWSER_WORD
                 + r"(?:\s+(?:window|tab))?\s*,?\s*(?:and\s+then|and|then|&)\s+" + _SEARCH_VERB
                 + r"\s+(?:for\s+)?(?P<q>.+)$", low)
    if m:
        return _web_search(t[m.start("q"):m.end("q")], m["b"])

    # search for <query> [in <browser>]  /  google <query>
    m = re.match(r"^(?:search(?:\s+(?:the\s+)?(?:web|internet|online))?|google)\s+(?:for\s+)?(?P<q>.+?)"
                 + _BROWSER_RE + "$", low)
    if m:
        rule = _web_search(t[m.start("q"):m.end("q")], m["browser"])
        if rule is not None:
            return rule

    # open <url-ish> [in <browser>]
    m = re.match(r"^(?:open|go to|visit|load)\s+(?P<url>(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?)"
                 + _BROWSER_RE + "$", low)
    if m:
        url = t[m.start("url"):m.end("url")]  # keep original casing of the path
        b = m["browser"]
        return Rule(f"open {normalize_url(url)}" + (f" in {b}" if b else ""), lambda: open_url(url, b),
                    lines=("Here it is.", "Here you go.", "There you go."))

    # new tab [in <browser>]
    m = re.match(r"^(?:open\s+)?(?:a\s+)?new\s+tab(?:\s+in\s+(?P<browser>safari|chrome|google chrome))?$", low)
    if m:
        b = BROWSERS.get(m["browser"]) if m["browser"] else None
        return Rule(f"new tab in {b or 'current/default browser'}", lambda: _new_tab(b),
                    lines=("Here's a new tab.", "New tab's ready."))

    # volume
    m = re.match(r"^(?:please\s+)?(?:(?:set|change|put|make|turn|increase|decrease|raise|lower|reduce|bump|adjust)"
                 r"(?:\s+(?:up|down))?\s+)?(?:the\s+)?(?:system\s+|mac\s+)?(?:volume|sound)(?:\s+level)?\s+"
                 r"(?:to\s+|at\s+)?(?P<n>\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        return volume_rule(min(int(m["n"]), 100))
    if low in ("mute", "mute volume", "mute sound", "mute the volume", "mute the sound"):
        return _script_rule("mute", "set volume output muted true", "muted", ("Muted.", "Sound's off."),
                            action={"kind": "mute", "on": True})
    if low in ("unmute", "unmute volume", "unmute sound", "unmute the volume", "unmute the sound"):
        return _script_rule("unmute", "set volume output muted false", "unmuted", ("Sound's back on.", "Unmuted."),
                            action={"kind": "mute", "on": False})
    m = re.match(r"^(?:(?P<v>increase|raise|decrease|lower|reduce)\s+(?:the\s+)?(?:volume|sound)"
                 r"|(?:turn\s+)?(?:the\s+)?(?:volume|sound)\s+(?P<d>up|down)"
                 r"|turn\s+(?P<d2>up|down)\s+(?:the\s+)?(?:volume|sound))$", low)
    if m:
        up = m["v"] in ("increase", "raise") or (m["d"] or m["d2"]) == "up"
        return volume_rule(delta=VOLUME_STEP if up else -VOLUME_STEP)

    # brightness: the brightness keys, a couple of presses at a time
    m = re.match(r"^(?:(?P<v>increase|raise|decrease|lower|reduce|dim)\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness"
                 r"|(?:turn\s+)?(?:the\s+)?(?:screen\s+|display\s+)?brightness\s+(?P<d>up|down)"
                 r"|turn\s+(?P<d2>up|down)\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness"
                 r"|make\s+(?:the\s+)?(?:screen|display)\s+(?P<adj>brighter|dimmer|darker)"
                 r"|dim\s+(?:the\s+)?(?:screen|display))$", low)
    if m:
        up = m["v"] in ("increase", "raise") or (m["d"] or m["d2"]) == "up" or m["adj"] == "brighter"
        return brightness_rule(BRIGHTNESS_STEP if up else -BRIGHTNESS_STEP)

    # media: Spotify/Music via AppleScript, YouTube etc. via the media key
    rule = _media_rule(low)
    if rule is not None:
        return rule

    # appearance (forgiving: "tune off dark mode", "switch to light mode", "dark mode")
    m = re.match(r"^(?:please\s+)?(?:(?P<verb>turn|switch|set|put|tune|toggle|enable|disable|activate|deactivate|use)"
                 r"(?:\s+to)?\s+)?(?:(?P<pre>on|off)\s+)?(?:the\s+)?(?P<mode>dark|light)\s+(?:mode|theme)"
                 r"(?:\s+(?P<post>on|off))?$", low)
    if m:
        if m["verb"] == "toggle":
            val = "not dark mode"
        else:
            on = (m["pre"] or m["post"] or ("off" if m["verb"] in ("disable", "deactivate") else "on")) == "on"
            val = "true" if (m["mode"] == "dark") == on else "false"
        return _dark_rule(val)
    if low in LOCK:
        return _script_rule("lock screen",
                            'tell application "System Events" to keystroke "q" using {control down, command down}',
                            "locked", ("Locked.",))
    if low in DISPLAY_SLEEP:
        return Rule("display sleep (pmset displaysleepnow)", lambda: (sh(["pmset", "displaysleepnow"])[0], "display asleep"),
                    lines=("Screen's off.",))

    # quit/close <app>
    m = re.match(r"^(?:quit|close|kill)\s+(?:the\s+)?(?P<app>[\w .&+-]+?)(?:\s+app)?$", t, re.I)
    if m and not re.search(r"\b(tab|tabs|window|windows|file|document|this|it|all)\b", m["app"], re.I):
        app = m["app"].strip()

        def _quit() -> tuple[bool, str]:
            ok, out = osascript(f"tell application {as_str(app)} to quit")
            return ok, (f"quit {app}" if ok else out)
        return Rule(f"quit {app}", _quit, lines=(f"Closed {app}.", f"{app}'s closed."))

    # open/launch <app>   (last, so URLs and tabs win)
    m = re.match(r"^(?:open|launch|start|run)\s+(?:the\s+)?(?P<app>[\w .&+-]+?)(?:\s+app)?$", t, re.I)
    if m and _looks_like_app_name(m["app"]):
        name = BROWSERS.get(m["app"].strip().lower(), m["app"].strip())
        return Rule(f"open app {name}", lambda: open_app(name), fallthrough_on_fail=True,
                    lines=(f"Here's {name}.", f"{name}'s open.", f"Opened {name}."))

    return None
