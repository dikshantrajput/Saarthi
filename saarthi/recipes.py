"""Route 2: saved recipes (Freefall calls them routines).

When the planner finishes a task, its executed steps are saved under the task text (with
--review, only after you confirm it worked). Asking the same task again replays them with no model call: same safety gate, risky
steps still ask. Element steps are found again by label, since [id] numbers change every run.
A recipe that fails is deleted and the task goes to the AI, which saves a fresh one.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

from saarthi import overlay_client as fx
from saarthi.intents import progress
from saarthi.tools import BY_ELEMENT, QUIET, UI_CHANGING, execute_tool, gate, label_for


def task_key(task: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s@./:-]", " ", task.lower())).strip()


class RecipeBook:
    def __init__(self, path: Path):
        self.path = path
        try:
            self.data: dict = json.loads(path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            self.data = {}

    def get(self, task: str) -> list[dict] | None:
        entry = self.data.get(task_key(task))
        return entry["steps"] if entry else None

    def save(self, task: str, steps: list[dict]) -> None:
        self.data[task_key(task)] = dict(task=task, steps=steps, saved=datetime.now().isoformat(timespec="seconds"))
        self._write()

    def forget(self, task: str) -> bool:
        found = self.data.pop(task_key(task), None) is not None
        if found:
            self._write()
        return found

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2))


def _resolve(ax, target: dict, tries: int = 4) -> int:
    """Find the element again by label, giving a just-opened window a moment to appear."""
    for i in range(tries):
        try:
            return ax.find_by_label(target.get("app"), target["label"])
        except ValueError:
            if i == tries - 1:
                raise
            time.sleep(0.5)
    raise AssertionError("unreachable")


def replay(steps: list[dict], io, ax, log, dry_run: bool = False) -> tuple[str, str]:
    """Returns (outcome, message). outcome: finished | failed | rejected"""
    for n, s in enumerate(steps, 1):
        io.checkpoint()
        name, a = s["tool"], dict(s["args"])
        try:
            if name in BY_ELEMENT:
                a["id"] = _resolve(ax, s["target"])
        except Exception as e:
            return "failed", f"step {n} ({name} {s['target'].get('label')!r}): {e}"
        text = progress(name, a, ax.label_of if ax is not None else None)
        if dry_run:
            io.step(text, "dry")
            io.say(f"    [dry-run] would run {label_for(name, a, ax)}")
            continue
        approved, _ = gate(io, name, a, ax)
        if not approved:
            io.step(text, "fail")
            return "rejected", label_for(name, a, ax)
        if name not in QUIET:
            fx.status(("recipe: " + label_for(name, a, ax))[:110])
        k = io.step(text) if name not in QUIET else None
        try:
            ok, out = execute_tool(name, a, ax)
        except Exception as e:
            ok, out = False, f"{type(e).__name__}: {e}"
        if k is not None:
            io.step(text, "ok" if ok else "fail", k)
        log.action(route="recipe", step=n, action=name, input=a, ok=ok, output=out[:300])
        if not ok:
            return "failed", f"step {n} ({name}): {out}"
        if name in ("run_shell", "run_applescript", "run_shortcut") and out.strip():
            io.say("      -> " + out.strip()[:500].replace("\n", "\n         "))  # no model to summarize it
        if name in UI_CHANGING:
            time.sleep(0.4)
    return "finished", f"replayed {len(steps)} saved step(s)"
