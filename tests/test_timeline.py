"""The step timeline (plain-words steps from the actions' intents) and errors with one fix."""
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from fakes import ARGS, FakeAX, FakeClient, Log, call

from saarthi import planner
from saarthi.errors import explain, split_fix
from saarthi.intents import progress, progressive
from saarthi.remote.session import EventBus, RemoteIO, Runner


@mock.patch("saarthi.planner.time.sleep", lambda s: None)
@mock.patch("saarthi.planner.fx.status", lambda *a, **k: None)
class Steps(unittest.TestCase):
    def steps(self, replies, **kw):
        bus = EventBus()
        io = RemoteIO(bus, auto=True, echo=False)
        planner.run_planner("t", NS(**{**vars(ARGS), **kw}), Log(), io=io, client=FakeClient(replies), ax=FakeAX())
        return [(e["n"], e["text"], e["state"]) for e in bus.since(0, 0) if e["type"] == "step"]

    def test_actions_become_plain_steps_and_lookups_stay_in_the_log(self):
        got = self.steps([[call("get_ui", 1, app=None, query="inbox"),
                           call("press", 2, id=1, intent="Read the first unread email"),
                           call("read_text", 3, app="Mail", max_chars=None),
                           call("done", 4, summary="x", answer="- y")]])
        self.assertEqual(got, [(1, "Reading the first unread email", "run"), (1, "Reading the first unread email", "ok"),
                               (2, "Reading the text in Mail", "run"), (2, "Reading the text in Mail", "ok")])

    def test_a_failed_step_is_marked(self):
        got = self.steps([[call("press", 1, id=99, intent="Open the report")], [call("done", 2, summary="x", answer=None)]])
        self.assertEqual(got[-1], (1, "Opening the report", "fail"))

    def test_dry_run_steps(self):
        got = self.steps([[call("press", 1, id=1, intent="Open the report"), call("done", 2, summary="x", answer=None)]],
                         dry_run=True)
        self.assertEqual(got, [(1, "Opening the report", "dry")])


class Words(unittest.TestCase):
    def test_progressive(self):
        self.assertEqual(progressive("Open your unread emails?"), "Opening your unread emails")
        self.assertEqual(progressive("Run the backup"), "Running the backup")
        self.assertEqual(progressive("Make a note"), "Making a note")
        self.assertEqual(progressive("Your new window"), "Your new window")  # not a verb: left alone
        self.assertEqual(progress("open_url", {"url": "https://mail.google.com/mail/u/0/#search/is%3Aunread"}),
                         "Opening your unread emails in Gmail")


class Errors(unittest.TestCase):
    def test_friendly_messages_split_into_problem_and_fix(self):
        self.assertEqual(split_fix("Can't reach OpenAI. Check this Mac's internet connection (retried 3 times)."),
                         ("Can't reach OpenAI.", "Check this Mac's internet connection (retried 3 times)."))
        problem, fix = explain("error", "BadRequestError: odd")
        self.assertEqual(problem, "BadRequestError: odd")
        self.assertTrue(fix.startswith("Try again."))
        self.assertEqual(explain("finished", "ok"), ("", ""))
        self.assertEqual(explain("stopped", ""), ("", ""))
        self.assertTrue(explain("max_steps", "")[1])

    def test_task_end_carries_them(self):
        bus = EventBus()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, i: {"outcome": "error", "final_text":
                   "OpenAI rejected the API key (401). Check the key in Saarthi Settings."},
                   lambda auto: RemoteIO(bus, auto, echo=False))
        r.start("x", {})
        r._thread.join(3)
        end = next(e for e in bus.since(0, 0) if e["type"] == "task_end")
        self.assertEqual((end["problem"], end["fix"]),
                         ("OpenAI rejected the API key (401).", "Check the key in Saarthi Settings."))


if __name__ == "__main__":
    unittest.main()
