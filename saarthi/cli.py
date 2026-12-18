"""saarthi command line: one command that tries each route, cheapest first.

  1 rules     fixed phrases -> open / AppleScript / pmset. No AI, ~instant.
              "open safari", "search youtube for lofi", "volume 30", "dark mode on", "lock screen"
  2 recipes   replay of a run you confirmed worked ("y" at the end). No AI.
  3 planner   AI with exact tools, no screenshots: shell, AppleScript, Shortcuts, deep links,
              menu bar, accessibility tree. Runs at low reasoning effort by default.
  4 screen    AI with screenshots + mouse/keyboard, only when the planner hands over or runs
              out of steps. OpenAI computer use by default; --screen claude for Claude.

Destructive-looking actions (rm, send, delete, buy, ...) always ask first, even with --auto.

Examples:
  saarthi "open safari"
  saarthi --auto "draft an email to sam@example.com about friday"
  saarthi --dry-run "turn on do not disturb"     # show the plan, change nothing
  saarthi --mode screen "add a meeting today at 12"   # screenshots and the mouse, step by step
  saarthi --mode show "make a note called Groceries" # through the visible app, cursor on each button
  saarthi --screen-only "draw a cat in excalidraw"
  saarthi --forget "draft an email to sam@example.com about friday"
  saarthi serve                                  # control this Mac from your phone (see README)
  saarthi bridge                                 # engine for the menu-bar app (JSON lines; see bridge.py)
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from saarthi.console import ConsoleIO

DEFAULT_OPENAI_MODEL = "gpt-6.1-terra"


def load_env() -> None:
    """Read settings from a .env file (current folder or a parent). Variables already set in
    the shell win, so `OPENAI_MODEL=... saarthi "..."` still overrides the file."""
    try:
        from dotenv import find_dotenv, load_dotenv
    except ImportError:
        return
    load_dotenv(find_dotenv(usecwd=True), override=False)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="saarthi", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", nargs="?", help="what you want done (asked for if omitted)")
    ap.add_argument("--auto", action="store_true", help="don't ask before normal actions (risky ones still ask)")
    ap.add_argument("--trust", action="store_true",
                    help="with --auto: don't ask before risky shell commands or scripts either; sending, "
                         "deleting, buying, sudo and shutting down still ask")
    ap.add_argument("--review", action="store_true",
                    default=os.environ.get("SAARTHI_REVIEW", "").lower() in ("1", "true", "yes"),
                    help="ask 'did it work?' after each task; only confirmed runs become recipes")
    ap.add_argument("--dry-run", action="store_true",
                    help="change nothing: show the matched rule/recipe, or let the AI plan with read-only tools")

    g = ap.add_argument_group("routes")
    g.add_argument("--mode", choices=["fast", "show", "screen"], default=os.environ.get("SAARTHI_MODE", "fast"),
                   help="fast: background commands and accessibility, then show the result (default). "
                        "show: do it through the visible app, cursor on each element. screen: every step "
                        "through screenshots and the real mouse (env SAARTHI_MODE)")
    g.add_argument("--no-rules", action="store_true", help="skip the fixed-phrase rules")
    g.add_argument("--no-recipes", action="store_true", help="don't replay or save recipes")
    g.add_argument("--no-screen", action="store_true", help="never fall back to screenshots")
    g.add_argument("--screen-only", action="store_true",
                   help="go straight to the screenshot route, skipping even the rules (--mode screen keeps them)")
    g.add_argument("--forget", action="store_true", help="delete the saved recipe for this task and exit")

    g = ap.add_argument_group("models")
    g.add_argument("--model", default=os.environ.get("OPENAI_MODEL", DEFAULT_OPENAI_MODEL),
                   help="OpenAI model for the planner and the OpenAI screen route (env OPENAI_MODEL)")
    g.add_argument("--effort", default=os.environ.get("SAARTHI_EFFORT", "low"),
                   help="planner reasoning effort (default low: most planner tasks are simple tool picks)")
    g.add_argument("--screen", choices=["openai", "claude"], default=os.environ.get("SAARTHI_SCREEN", "openai"),
                   help="screen route backend (env SAARTHI_SCREEN)")
    g.add_argument("--claude-model", default=os.environ.get("SAARTHI_CLAUDE_MODEL", "claude-opus-5-5"),
                   help="model for --screen claude (env SAARTHI_CLAUDE_MODEL)")
    g.add_argument("--screen-effort", default=None, help="reasoning effort for the screen route")

    g = ap.add_argument_group("limits")
    # A long job (filling in a launch form, a few emails in a row) takes 20-30 planner calls.
    g.add_argument("--max-steps", type=int, default=int(os.environ.get("SAARTHI_MAX_STEPS", 40)),
                   help="max planner model calls per task (env SAARTHI_MAX_STEPS)")
    g.add_argument("--screen-steps", type=int, default=int(os.environ.get("SAARTHI_SCREEN_STEPS", 60)),
                   help="max screen model calls per task (env SAARTHI_SCREEN_STEPS)")
    g.add_argument("--width", type=int, default=1280, help="long edge of screenshots sent to the model")
    g.add_argument("--settle", type=float, default=1.5, help="max seconds to wait for the screen to settle")
    g.add_argument("--runs-dir", type=Path, default=Path(os.environ.get("SAARTHI_RUNS", "runs")),
                   help="where logs, results.jsonl and recipes.json go (env SAARTHI_RUNS)")
    return ap


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["bridge"]:  # the menu-bar app's engine; its settings come from the app, not .env
        from saarthi.bridge import main as bridge
        bridge(argv[1:])
        return
    load_env()  # before the parser: its defaults come from the environment
    if argv[:1] == ["serve"]:
        from saarthi.remote.server import main as serve
        serve(argv[1:])
        return

    args = build_parser().parse_args(argv)
    task = args.task or input("Task: ").strip()
    if not task:
        sys.exit("No task given")

    if args.forget:
        from saarthi.recipes import RecipeBook
        book = RecipeBook(args.runs_dir / "recipes.json")
        print("Recipe deleted." if book.forget(task) else "No recipe saved for that task.")
        return

    from saarthi.pipeline import run_task
    run_task(task, args, ConsoleIO(args.auto))


if __name__ == "__main__":
    main()
