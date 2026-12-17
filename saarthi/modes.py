"""How Saarthi works on a task: Fast, Show me, or Screen control.

- fast    rules -> recipes -> planner (accessibility, shell, scripts, EventKit) -> at most a few
          looks when stuck, then the result is shown in the app where the work happened.
          Fastest and cheapest. Some apps ask once for permission to be controlled.
- show    the same routes, but the planner works through the visible UI: it brings the app to the
          front and glides the cursor to each element before pressing or typing. Scripts only to
          read, or when the UI route failed (and it says so).
- screen  every task through screenshots and the real mouse and keyboard (the screen route). Needs
          only Screen Recording and Accessibility: no per-app prompts, works in any app, and every
          step can be watched on the phone. Slower (about 5-10 s a step) and costs more.

Shortcut rules (volume, media, dark mode, opening apps) stay instant in every mode.

Where the mode comes from, strongest first: a phrase in the task ("do it on screen"), the phone's
own choice for tasks sent from it, the Mac's setting (or the CLI's --mode). Dry run is separate:
any mode can be dry-run.
"""

from __future__ import annotations

import re

MODES = ("fast", "show", "screen")
DEFAULT = "fast"
NAMES = {"fast": "Fast", "show": "Show me", "screen": "Screen control"}
# The one-line "why", the same on the Mac, the phone and in the docs.
WHY = {
    "fast": "Fastest and cheapest: works in the background, then shows you the result. "
            "Some apps ask once for permission to be controlled.",
    "show": "Does it in the app in front of you, moving the cursor to each button before it clicks, "
            "so you can follow along.",
    "screen": "Every step through screenshots and the real mouse: no app permissions, works in any app, "
              "and you can watch each step on your phone. Slower (about 5–10 s a step) and costs more.",
}
# Shown once on the phone when it first connects while the Mac is in Fast.
PHONE_CARD = ("Controlling from your phone? Screen control lets you watch every step here and never stops "
              "for app permissions on the Mac. It's slower and costs a bit more.")

# Per-task overrides: a phrase in the task, no model call. The phrase is taken out of the task, so
# "open safari quickly" still matches the rule for "open safari".
_OVERRIDES = [
    ("screen", re.compile(r"[,;]?\s*\b(?:(?:please\s+)?use\s+the\s+screen(?:\s+for\s+(?:it|this|that))?|"
                          r"do\s+(?:it|this|that)\s+on\s+(?:the\s+)?screen|on\s+(?:the\s+)?screen\s+please|"
                          r"with\s+screen\s+control|using\s+(?:the\s+)?screen(?:\s+control)?)\b[,;]?", re.I)),
    ("show", re.compile(r"^\s*show\s+me\s+how\s+(?:to\s+|you(?:'d)?\s+|i\s+(?:can|would|could)\s+)?|"
                        r"[,;]?\s*\b(?:and\s+)?show\s+me\s+how(?:\s+(?:it'?s|you)\s+done)?\s*$", re.I)),
    ("fast", re.compile(r"[,;]?\s*\b(?:quickly|real\s+quick|in\s+the\s+background)\b[,;]?", re.I)),
]


def normalize(mode) -> str | None:
    """'fast' | 'show' | 'screen' from anything a person, the app or the phone might send; None if unknown."""
    m = str(mode or "").strip().lower().replace("_", " ").replace("-", " ")
    return {"fast": "fast", "background": "fast", "show": "show", "show me": "show", "guide": "show",
            "screen": "screen", "screen control": "screen", "screen only": "screen"}.get(m)


def override(task: str) -> tuple[str | None, str]:
    """(mode named in the task or None, the task without that phrase)."""
    for mode, rx in _OVERRIDES:
        m = rx.search(task or "")
        if m:
            rest = " ".join((task[:m.start()] + " " + task[m.end():]).split()).strip(" ,;")
            return mode, rest or task
    return None, task


def resolve(task: str, base: str | None) -> tuple[str, str, str]:
    """(mode, task to run, where the mode came from: 'task' | 'setting')."""
    named, rest = override(task)
    if named:
        return named, rest, "task"
    return normalize(base) or DEFAULT, task, "setting"


def receipt(mode: str, steps: int, secs: float) -> str:
    """"Screen control · 6 steps · 48 s", for the result card and summary.json."""
    return f"{NAMES.get(mode, mode)} · {steps} step{'s' if steps != 1 else ''} · {secs:.0f} s"
