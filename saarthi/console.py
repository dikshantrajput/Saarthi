"""How the agent talks to the person. ConsoleIO is the terminal version; a remote
version (phone, chat) only needs the same three members: auto, say(), confirm()."""

from __future__ import annotations


class ConsoleIO:
    def __init__(self, auto: bool):
        self.auto = auto

    def say(self, text: str) -> None:
        print(text)

    def step(self, text: str, state: str = "run", n: int | None = None, **meta) -> int:
        """A step in plain words, for a front end's timeline ("Opening your unread emails").
        Without n it starts a new step and returns its number; with n it updates that step.
        state: run | ok | fail | skipped | dry. The terminal already prints the exact call.
        meta: app, phase (a new phase starts here): what the narrator uses (narrator.py)."""
        if n is None:
            self._steps = getattr(self, "_steps", 0) + 1
            return self._steps
        return n

    def tell(self, text: str, kind: str = "milestone") -> None:
        """A line for the person while the task runs (the planner's tell_user)."""
        print(f"  » {text}")

    def checkpoint(self) -> None:
        """Called between steps and before every action. The remote IO raises
        KeyboardInterrupt here when Stop is pressed; in a terminal, Ctrl+C does that."""

    def confirm(self, label: str, risk: str, intent: str = "") -> tuple[bool, str | None]:
        """Returns (approved, reason). reason None = stop the whole run.
        Risky actions always ask, even in auto mode, and need an explicit y.
        intent: the same step as one plain question (intents.py), shown above the raw call."""
        if not risk and self.auto:
            return True, ""
        if intent:
            print(f"    {intent}")
        warn = f"  ⚠ {risk}, confirm" if risk else ""
        opts = "[y / n]" if risk else "[Enter=yes / a=yes to all / n=reject]"
        ans = input(f"    run {label}?{warn} {opts} ").strip().lower()
        if ans == "a" and not risk:
            self.auto = True
        approved = ans in ("y", "yes") if risk else ans not in ("n", "no", "q")
        if approved:
            return True, ""
        why = input("    why (shown to the model; empty = stop the run): ").strip()
        return False, (why or None)

    def ask_verdict(self) -> str:
        try:
            return input("Did it actually complete the task? [y/n/partial] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return ""
