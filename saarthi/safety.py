"""What always needs a human yes, even with --auto."""

from __future__ import annotations

import re

RISKY_COMMAND = re.compile(
    r"\b(rm|rmdir|srm|sudo|kill|killall|pkill|shutdown|reboot|halt|diskutil|mkfs|dd|chmod|chown|"
    r"launchctl|crontab|tmutil|csrutil|mv|curl|wget|scp|rsync|ssh)\b"
    r"|\bdefaults\s+delete\b|\bgit\s+(push|reset|clean)\b|\bnetworksetup\s+-set"
    r"|>\s*[~/]|\bdelete\b|\btrash\b|\berase\b|\bsend\b|outgoing message|shut down|\brestart\b"
    r"|log out|\bformat\b|do shell script",
    re.I,
)
RISKY_LABEL = re.compile(
    r"\b(delete|remove|erase|send|pay|buy|purchase|place order|checkout|empty trash|sign out|log out|"
    r"shut down|restart|discard|don.t save|unsubscribe|transfer|uninstall|move to trash)\b",
    re.I,
)
RISKY_KEYS = re.compile(r"(cmd|command|super).*\b(backspace|delete)\b", re.I)


def is_risky_command(text: str) -> bool:
    return bool(RISKY_COMMAND.search(text or ""))


def is_risky_label(text: str) -> bool:
    return bool(RISKY_LABEL.search(text or ""))


def risk_reason(name: str, a: dict, label_of=None) -> str:
    """Non-empty when this planner tool call must be confirmed even in --auto mode.
    label_of(id) -> element label, for press/fill."""
    if name == "run_shell" and is_risky_command(a.get("command", "")):
        return "destructive-looking shell command"
    if name == "run_applescript" and is_risky_command(a.get("script", "")):
        return "destructive-looking AppleScript"
    if name == "press_menu" and is_risky_label(a.get("path", "")):
        return "menu item looks destructive"
    if name in ("press", "fill") and label_of is not None:
        label = label_of(int(a.get("id", -1)))
        if is_risky_label(label):
            return f"element {label!r} looks destructive"
    if name == "click_at" and is_risky_label(a.get("intent", "")):
        return "click looks destructive"
    if name == "calendar" and a.get("action") == "delete":
        return "deletes a calendar event"
    if name == "key" and RISKY_KEYS.search(a.get("combo", "")):
        return "delete key combo"
    if name == "open_url" and re.match(r"^\s*(file|javascript):", a.get("url", ""), re.I):
        return "local/javascript URL"
    return ""
