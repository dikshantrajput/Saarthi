"""Fakes for driving the planner and recipes without an API or touching the Mac."""
import json
from types import SimpleNamespace as NS

from saarthi.console import ConsoleIO


def call(name, i, **args):
    return NS(type="function_call", name=name, call_id=f"c{i}", arguments=json.dumps(args))


class FakeClient:
    """Returns scripted replies; records every request."""
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.responses = self

    def create(self, **kw):
        self.requests.append(kw)
        return NS(id=f"r{len(self.requests)}", output=self.replies.pop(0), output_text="",
                  usage=NS(input_tokens=10, output_tokens=5))


class FakeAX:
    LABELS = {1: "Compose", 2: "Send"}

    def __init__(self):
        self.pressed = []
        self.cache = {i: (None, lab) for i, lab in self.LABELS.items()}
        self.cache_app = "Mail"

    def frontmost(self): return "Mail"
    def running_apps(self): return ["Mail"]
    def snapshot(self, app, query, limit=150): return "App: Mail\n[1] button 'Compose'\n[2] button 'Send'"
    def label_of(self, i): return self.cache.get(i, (None, ""))[1]

    def find_by_label(self, app, label):
        for i, (_, lab) in self.cache.items():
            if lab == label:
                return i
        raise ValueError(f"no element labelled {label!r}")

    def read_text(self, app, max_chars=6000, skip_apps=()):
        self.read = getattr(self, "read", []) + [(app, max_chars)]
        return "Text of Mail\nInbox\nRahul: Report attached. Here is the Q3 report."[:max_chars]

    def press(self, i):
        if i == 99:
            raise ValueError("element [99] is gone")
        self.pressed.append(i)
        return f"pressed [{i}]"


class SilentIO(ConsoleIO):
    def __init__(self, answers=None):
        super().__init__(auto=True)
        self.lines, self.asked, self.answers = [], [], list(answers or [])
        self.intents = []  # the plain-language question of every confirm, asked or not
        self.tells, self.steps = [], []

    def say(self, text): self.lines.append(text)
    def tell(self, text, kind="milestone"): self.tells.append((kind, text))

    def step(self, text, state="run", n=None, **meta):
        self.steps.append((text, state, meta))
        return super().step(text, state, n)

    def confirm(self, label, risk, intent=""):
        self.intents.append(intent)
        if risk:
            self.asked.append(label)
            return self.answers.pop(0) if self.answers else (False, None)
        return True, ""


class Log:
    def __init__(self): self.actions = []
    def action(self, **kw): self.actions.append(kw)


ARGS = NS(model="fake", effort=None, max_steps=5, dry_run=False, auto=True)
