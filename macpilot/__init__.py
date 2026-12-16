"""macpilot: a macOS agent that tries the most deterministic route first.

Routes, cheapest first:
  rules     fixed phrases -> `open`, AppleScript, pmset (no AI)
  recipes   replay of a plan you already confirmed worked (no AI)
  planner   AI with exact tools: shell, AppleScript, Shortcuts, menus, accessibility tree
  screen    AI with screenshots + mouse/keyboard (OpenAI or Claude computer use)
"""

__version__ = "0.2.0"
