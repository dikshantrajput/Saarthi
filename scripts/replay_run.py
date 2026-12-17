"""Replay run 20261216-225012 ("open my Gmail ... draft a reply") through the planner with a
scripted fake model and a fake Mac, and count what each model call would send. No API calls.

The run's log keeps only the first 300 chars of each tool output, so the outputs here are
rebuilt at the sizes the log records (read_text 10000/12000 chars, a 134-element UI list...).
Input tokens are estimated as characters / 4 (instructions + tools + the whole conversation the
server would see, following previous_response_id when it is used); an image counts 1100 tokens.

    python scripts/replay_run.py            # the old run's 16 planner calls, then the new 5-call plan
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from fakes import Log, SilentIO  # noqa: E402

from saarthi import planner  # noqa: E402

IMAGE_TOKENS = 1100
WINDOW = "Window: 'Building AI agents with Angie Jones - Gmail - Google Chrome'"
EMAIL = ("Gergely Orosz from The Pragmatic Engineer: Building AI agents with Angie Jones. Agentic AI "
         "Foundation VP Angie Jones explains why roughly 95% AI adoption barely moved shipping speed at Block. ")


def page(n: int) -> str:
    """Gmail-like page text, n chars."""
    rows = "".join(f"Sender {i} | Subject line number {i} about something | a snippet of the email body {i}\n"
                   for i in range(400))
    return (EMAIL + rows)[:n]


def ui(n_elements: int, head: str = "") -> str:
    lines = [f"[{i}] button 'Some control number {i} with a label'" for i in range(1, n_elements + 1)]
    return f"App: Google Chrome  {WINDOW}  ({n_elements} elements{head})\n" + "\n".join(lines)


class ReplayAX:
    """Returns outputs the size of the logged ones. The first press of the email row fails as in the run."""

    def __init__(self):
        self.cache = {i: (None, f"label {i}") for i in range(1, 200)}
        self.cache_app = "Google Chrome"
        self.failed_once = False
        self.reads = []

    def frontmost(self): return "Google Chrome"
    def running_apps(self): return ["Finder", "Google Chrome", "Code"]
    def label_of(self, i): return self.cache.get(i, (None, ""))[1]

    def snapshot(self, app, query, limit=150):
        if query is None:
            return ui(min(limit, 134))
        n = {"building ai agents": 7, "reply": 3}.get(query.lower(), 0)
        return ui(n, f" matching {query!r}") if n else ui(0, f" matching {query!r}") + "\nNo matching elements."

    def read_text(self, app, max_chars=6000, skip_apps=()):
        self.reads.append(max_chars)
        return f"Text of Google Chrome, {WINDOW} ({max_chars} chars)\n" + page(max_chars)

    def press(self, i):
        if self.label_of(i) == "label 3" and not self.failed_once and getattr(self, "stale_first", True):
            self.failed_once = True
            raise ValueError("element [3] 'Building AI agents with Angie Jones' is gone (UI changed); use the newest UI list")
        return f"pressed [{i}] {self.label_of(i)!r}"

    def look(self, *a, **k): raise AssertionError("no look in this replay")


def _text_of(item) -> tuple[int, int]:
    """(chars, images) of one input/output item, however it is shaped."""
    if isinstance(item, NS):
        item = vars(item)
    if isinstance(item, str):
        return len(item), 0
    if isinstance(item, dict):
        if item.get("type") == "input_image":
            return 0, 1
        chars = imgs = 0
        for k, v in item.items():
            if k in ("call_id", "type", "role", "id"):
                continue
            if isinstance(v, (list, dict, NS)):
                for sub in (v if isinstance(v, list) else [v]):
                    c, i = _text_of(sub)
                    chars, imgs = chars + c, imgs + i
            elif isinstance(v, str):
                chars += len(v)
        return chars, imgs
    return 0, 0


class CountingClient:
    """A scripted model that counts what the server would hold in context for each call."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.responses = self
        self.calls: list[int] = []
        self.fixed: list[int] = []   # instructions + tools: the same every call (prompt-cached)
        self.ctx: dict[str, list] = {}

    def create(self, **kw):
        base = list(self.ctx.get(kw.get("previous_response_id"), [])) if kw.get("previous_response_id") else []
        convo = base + list(kw["input"])
        fixed = len(kw["instructions"]) + len(json.dumps(kw["tools"]))
        chars, imgs = fixed, 0
        for item in convo:
            c, i = _text_of(item)
            chars, imgs = chars + c, imgs + i
        tokens = chars // 4 + imgs * IMAGE_TOKENS
        self.calls.append(tokens)
        self.fixed.append(fixed // 4)
        out = self.replies.pop(0)
        rid = f"r{len(self.calls)}"
        self.ctx[rid] = convo + out
        return NS(id=rid, output=out, output_text="", usage=NS(input_tokens=tokens, output_tokens=40))


def fc(tool, i, **args):
    return NS(type="function_call", name=tool, call_id=f"c{i}", arguments=json.dumps(args))


def old_script():
    """The run's planner phase, call by call (from actions.jsonl): 16 model calls."""
    return [
        [fc("tell_user", 1, text="Getting your inbox", kind="milestone")],
        [fc("open_url", 2, url="https://mail.google.com/mail/u/0/#inbox", browser="Google Chrome",
            intent="Open Gmail")],
        [fc("wait", 3, seconds=2)],
        [fc("read_text", 4, app="Google Chrome", max_chars=10000)],
        [fc("get_ui", 5, app="Google Chrome", query="Building AI agents")],
        [fc("press", 6, id=3, intent="Open the latest email")],                 # fails: UI changed
        [fc("open_app", 7, name="Google Chrome")],
        [fc("get_ui", 8, app="Google Chrome", query="Building AI agents")],
        [fc("press", 9, id=3, intent="Open the latest email")],
        [fc("read_text", 10, app="Google Chrome", max_chars=12000)],
        [fc("tell_user", 11, text="It's from The Pragmatic Engineer", kind="finding")],
        [fc("get_ui", 12, app="Google Chrome", query="Reply")],
        [fc("press", 13, id=3, intent="Start a reply")],
        [fc("get_ui", 14, app="Google Chrome", query="Message Body")],
        [fc("get_ui", 15, app="Google Chrome", query=None)],
        [fc("use_screen", 16, reason="can't find the message body", progress="Reply pressed")],
    ]


REPLY = "Hi Gergely,\n\nThanks for sharing this conversation with Angie.\n\nBest"


def new_script():
    """What the new prompt asks for: 5 model calls, no screenshots."""
    return [
        [fc("tell_user", 1, text="Getting your inbox", kind="milestone"),
         fc("open_url", 2, url="https://mail.google.com/mail/u/0/#inbox", browser="Google Chrome", intent="Open Gmail"),
         fc("wait", 3, seconds=2), fc("read_text", 4, app="Google Chrome", max_chars=None)],
        [fc("press", 5, id=3, intent="Open the first email"), fc("wait", 6, seconds=1),
         fc("read_text", 7, app="Google Chrome", max_chars=None)],                # press auto-retries
        [fc("tell_user", 8, text="It's from The Pragmatic Engineer", kind="finding"),
         fc("get_ui", 9, app="Google Chrome", query="Reply")],
        [fc("press", 10, id=3, intent="Start a reply")],                         # focus line shows the box
        [fc("type_text", 11, text=REPLY), fc("done", 12, summary="Your reply is drafted.")],
    ]


def replay(script, stale_retry: bool, max_steps: int = 20) -> tuple[list[int], dict]:
    ax = ReplayAX()
    ax.stale_first = not stale_retry   # the new press re-finds a stale element by itself
    client = CountingClient(script)
    args = NS(model="fake", effort=None, max_steps=max_steps, dry_run=False, auto=True)
    with mock.patch("saarthi.planner.time.sleep", lambda s: None), \
            mock.patch("saarthi.planner.fx.status", lambda *a, **k: None), \
            mock.patch("saarthi.tools.time.sleep", lambda s: None), \
            mock.patch("saarthi.tools.open_url", lambda u, b=None: (True, f"opened {u}")), \
            mock.patch("saarthi.tools.open_app", lambda n: (True, f"opened {n}")), \
            mock.patch("saarthi.tools.type_text", lambda t: None):
        outcome, _, stats = planner.run_planner("open my Gmail and see the first email and draft a reply for that",
                                                args, Log(), io=SilentIO(), client=client, ax=ax)
    return client.calls, dict(outcome=outcome, model_calls=stats["model_calls"], fixed=sum(client.fixed))


def show(name: str, calls: list[int], info: dict) -> None:
    convo = sum(calls) - info["fixed"]
    print(f"{name}: {info['model_calls']} calls ({info['outcome']}), input tokens {sum(calls):,} "
          f"(conversation {convo:,} + prompt and tools {info['fixed']:,}); per call {', '.join(f'{c:,}' for c in calls)}")


if __name__ == "__main__":
    which = sys.argv[1:] or ["old", "new"]
    if "old" in which:
        show("old run's 16 calls", *replay(old_script(), stale_retry=False, max_steps=16))
    if "new" in which:
        show("new 5-call plan   ", *replay(new_script(), stale_retry=True))
