"""Keyboard input and the Accessibility permission check."""

from __future__ import annotations

import subprocess
import sys

# Every key name the models use -> pyautogui's name on macOS.
# Claude sends xdotool-style names ("super", "Return"); OpenAI sends "ArrowUp", "CMD", ...
KEY_MAP = {
    "super": "command", "cmd": "command", "command": "command", "meta": "command",
    "win": "command", "windows": "command",
    "ctrl": "ctrl", "control": "ctrl", "alt": "option", "option": "option", "opt": "option",
    "shift": "shift",
    "return": "enter", "enter": "enter", "kp_enter": "enter",
    "escape": "esc", "esc": "esc", "tab": "tab", "space": "space",
    "backspace": "backspace", "delete": "delete", "del": "delete",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "page_up": "pageup", "prior": "pageup", "pageup": "pageup",
    "page_down": "pagedown", "next": "pagedown", "pagedown": "pagedown",
    "home": "home", "end": "end", "insert": "insert", "capslock": "capslock",
}


def map_key(name: str) -> str:
    k = name.strip().lower()
    if k in KEY_MAP:
        return KEY_MAP[k]
    if k.startswith("f") and k[1:].isdigit():
        return k
    if len(k) == 1:
        return k
    raise ValueError(f"Unknown key name: {name!r}")


def parse_combo(text: str) -> list[str]:
    """'cmd+shift+t' -> ['command', 'shift', 't']"""
    return [map_key(p) for p in text.split("+") if p]


class Modifiers:
    """Hold modifier keys down for the duration of one action."""

    def __init__(self, combo: str | None):
        self.keys = parse_combo(combo) if combo else []

    def __enter__(self):
        import pyautogui
        for k in self.keys:
            pyautogui.keyDown(k)

    def __exit__(self, *_):
        import pyautogui
        for k in reversed(self.keys):
            pyautogui.keyUp(k)


def press_combo(combo: str, repeat: int = 1) -> None:
    import pyautogui
    keys = parse_combo(combo)
    for _ in range(repeat):
        pyautogui.hotkey(*keys, interval=0.03)


def type_text(text: str) -> None:
    import pyautogui
    if text.isascii():
        pyautogui.write(text, interval=0.01)
    else:  # pyautogui can't type unicode; paste it instead
        subprocess.run(["pbcopy"], input=text.encode(), check=True)
        pyautogui.hotkey("command", "v")


def accessibility_trusted() -> bool:
    if sys.platform != "darwin":
        return True
    import ctypes
    import ctypes.util
    lib = ctypes.util.find_library("ApplicationServices") or \
        "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
    ax = ctypes.cdll.LoadLibrary(lib)
    ax.AXIsProcessTrusted.restype = ctypes.c_bool
    return bool(ax.AXIsProcessTrusted())


def accessibility_works() -> bool:
    """A real probe, not just AXIsProcessTrusted: read the frontmost app's windows. After an ad-hoc
    rebuild macOS can report the app as trusted while refusing every call (a stale grant)."""
    if not accessibility_trusted():
        return False
    try:
        from saarthi.accessibility import AX
        return AX().probe_front()
    except Exception:
        return True  # can't tell (no PyObjC): don't block


def require_accessibility() -> None:
    """macOS silently drops synthetic clicks/keys unless the app running Python
    (Terminal, iTerm, VS Code...) has Accessibility permission. Fail loudly instead."""
    from saarthi.errors import accessibility_help, in_app
    if not accessibility_trusted():
        if in_app():
            sys.exit("Accessibility permission is missing for Saarthi, so clicks and keys would be ignored. "
                     "Open Saarthi's setup screen (menu-bar icon) and turn it on.")
        sys.exit(
            "Accessibility permission is missing, so mouse/keyboard input would be ignored.\n"
            "System Settings -> Privacy & Security -> Accessibility: turn on the app you run this from\n"
            "(Terminal / iTerm / Visual Studio Code), then quit and reopen that app and try again."
        )
    if not accessibility_works():
        sys.exit(accessibility_help())
