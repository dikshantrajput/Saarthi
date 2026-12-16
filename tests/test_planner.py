"""Drive the planner loop with a fake model and a fake accessibility layer."""
import unittest
from types import SimpleNamespace as NS
from unittest import mock

from fakes import ARGS, FakeAX, FakeClient, Log, SilentIO, call

from saarthi import planner


@mock.patch("saarthi.planner.time.sleep", lambda s: None)
@mock.patch("saarthi.planner.fx.status", lambda *a, **k: None)
class PlannerLoop(unittest.TestCase):
    def run_planner(self, replies, ax=None, io=None, task="t"):
        client = FakeClient(replies)
        ax = ax or FakeAX()
        result = planner.run_planner(task, ARGS, Log(), io=io or SilentIO(), client=client, ax=ax)
        return result, client, ax

    def test_action_and_done_in_one_reply_is_one_call(self):
        (outcome, text, stats), _, ax = self.run_planner(
            [[call("press", 1, id=1), call("done", 2, summary="opened compose")]])
        self.assertEqual((outcome, text, stats["model_calls"]), ("finished", "opened compose", 1))
        self.assertEqual(ax.pressed, [1])

    def test_tell_user_rides_along_with_actions_and_costs_no_model_call(self):
        io = SilentIO()
        (outcome, _, stats), client, ax = self.run_planner(
            [[call("tell_user", 1, text="Found 3 unread", kind="milestone"), call("press", 2, id=1),
              call("tell_user", 3, text="First one's from Amagi", kind="finding"),
              call("done", 4, summary="read them", answer="- Amagi")]], io=io, task="read my emails and tell me")
        self.assertEqual((outcome, stats["model_calls"], stats["actions"]), ("finished", 1, 1))
        self.assertEqual(io.tells, [("milestone", "Found 3 unread"), ("finding", "First one's from Amagi")])
        self.assertEqual((stats["tells"], stats["tell_only_turns"]), (2, 0))
        self.assertEqual(ax.pressed, [1])
        self.assertNotIn("tell_user", [s["tool"] for s in stats["steps"]])  # recipes never replay it
        tools = {t["name"] for t in client.requests[0]["tools"]}
        self.assertIn("tell_user", tools)
        self.assertIn("never on its own", client.requests[0]["instructions"])

    def test_a_tell_user_alone_is_counted(self):
        (_, _, stats), _, _ = self.run_planner([[call("tell_user", 1, text="Opening Gmail", kind="milestone")],
                                                [call("done", 2, summary="x")]])
        self.assertEqual((stats["model_calls"], stats["tell_only_turns"]), (2, 1))

    def test_steps_carry_the_app_and_a_new_phase(self):
        io = SilentIO()
        self.run_planner([[call("open_url", 1, url="https://mail.google.com/mail/u/0/#search/is%3Aunread", browser=None),
                           call("read_text", 2, app="Google Chrome", max_chars=None),
                           call("read_text", 3, app="Google Chrome", max_chars=None),
                           call("done", 4, summary="x", answer="- a")]], io=io)
        runs = [(t, m) for t, st, m in io.steps if st == "run"]
        self.assertEqual(runs[0], ("Opening your unread emails in Gmail", {"app": "Gmail", "phase": True}))
        self.assertTrue(runs[1][1]["phase"])      # another app, and the first reading
        self.assertFalse(runs[2][1]["phase"])     # the same again: not a milestone

    def test_ui_list_is_attached_up_front(self):
        _, client, _ = self.run_planner([[call("done", 1, summary="x")]])
        self.assertIn("[1] button 'Compose'", client.requests[0]["input"][0]["content"])

    def test_failure_skips_rest_of_batch(self):
        (outcome, text, _), client, ax = self.run_planner([
            [call("press", 1, id=99), call("press", 2, id=1), call("done", 3, summary="x")],
            [call("done", 4, summary="recovered")],
        ])
        self.assertEqual(ax.pressed, [])                     # nothing after the failure ran
        outs = [i["output"] for i in client.requests[1]["input"] if i.get("type") == "function_call_output"]
        self.assertTrue(outs[0].startswith("ERROR"))
        self.assertTrue(all("earlier action" in o for o in outs[1:]))
        self.assertEqual((outcome, text), ("finished", "recovered"))

    def test_unchanged_ui_is_not_resent(self):
        _, client, _ = self.run_planner([
            [call("press", 1, id=99)],                       # fails -> UI re-attached
            [call("done", 2, summary="x")],
        ])
        ui_msgs = [i["content"] for i in client.requests[1]["input"] if i.get("role") == "user"]
        self.assertEqual(ui_msgs, [planner.UI_UNCHANGED])     # same list as the first turn: not re-sent

    def test_risky_press_asks_even_in_auto_and_rejection_stops(self):
        io = SilentIO(answers=[(False, None)])
        (outcome, _, _), _, ax = self.run_planner([[call("press", 1, id=2), call("done", 2, summary="sent")]], io=io)
        self.assertEqual(len(io.asked), 1)                  # "Send" button needed a yes
        self.assertEqual((outcome, ax.pressed), ("rejected", []))

    def test_steps_are_recorded_by_label_for_recipes(self):
        (_, _, stats), _, _ = self.run_planner([[call("press", 1, id=1), call("done", 2, summary="x")]])
        self.assertEqual(stats["steps"], [{"tool": "press", "args": {"id": 1},
                                           "target": {"app": "Mail", "label": "Compose"}}])

    def test_answer_is_passed_through(self):
        answer = "- **Rahul**: Q3 report. The report is attached."
        (outcome, text, stats), _, _ = self.run_planner(
            [[call("read_text", 1, app="Mail", max_chars=None),
              call("done", 2, summary="Read your unread email.", answer=answer)]],
            task="read my unread email and tell me")
        self.assertEqual((outcome, text, stats["answer"]), ("finished", "Read your unread email.", answer))
        self.assertEqual(stats["warnings"], [])

    def test_read_text_is_offered_and_read_only(self):
        _, client, _ = self.run_planner([[call("done", 1, summary="x", answer=None)]])
        tools = {t["name"]: t for t in client.requests[0]["tools"]}
        self.assertIn("read_text", tools)
        self.assertIn("answer", tools["done"]["parameters"]["properties"])
        self.assertIn("read_text", client.requests[0]["instructions"])
        # read-only: runs without asking, and still runs in a dry run (it changes nothing)
        io = SilentIO()
        args = NS(**{**vars(ARGS), "dry_run": True})
        ax = FakeAX()
        client = FakeClient([[call("read_text", 1, app=None, max_chars=100000)],
                             [call("done", 2, summary="x", answer="- one")]])
        planner.run_planner("read it", args, Log(), io=io, client=client, ax=ax)
        self.assertEqual(io.intents, [])
        self.assertEqual(ax.read, [(None, 20000)])           # capped
        outs = [i["output"] for i in client.requests[1]["input"] if i.get("type") == "function_call_output"]
        self.assertIn("Q3 report", outs[0])

    def test_question_without_answer_warns_once_and_does_not_loop(self):
        io = SilentIO()
        log = Log()
        client = FakeClient([[call("done", 1, summary="Read your first three unread emails.", answer=None)]])
        outcome, _, stats = planner.run_planner("read my first 3 unread emails and tell me", ARGS, log,
                                                io=io, client=client, ax=FakeAX())
        self.assertEqual((outcome, stats["model_calls"]), ("finished", 1))
        self.assertEqual(stats["warnings"], ["no_answer"])
        self.assertIn(planner.NO_ANSWER_WARNING, io.lines)
        self.assertEqual(log.actions[-1]["action"], "warning")

    def test_a_task_that_only_does_something_needs_no_answer(self):
        io = SilentIO()
        (_, _, stats), _, _ = self.run_planner([[call("press", 1, id=1), call("done", 2, summary="x", answer=None)]],
                                               io=io, task="open a new compose window")
        self.assertEqual(stats["warnings"], [])
        self.assertNotIn(planner.NO_ANSWER_WARNING, io.lines)

    def test_terminal_ui_is_never_sent(self):
        ax = FakeAX()
        ax.frontmost = lambda: "Code"
        self.assertNotIn("[1]", planner.ui_context(ax))


class Questions(unittest.TestCase):
    def test_which_tasks_ask_for_information(self):
        for t in ["read my first 3 unread emails and tell me", "what is on my calendar today", "is wifi on?",
                  "summarize this page", "how many unread emails do I have", "mujhe batao kitne mails hain"]:
            self.assertTrue(planner.asks_for_information(t), t)
        for t in ["open safari", "volume 30", "make a note called Groceries", "turn on do not disturb",
                  "send the email to rahul"]:
            self.assertFalse(planner.asks_for_information(t), t)


if __name__ == "__main__":
    unittest.main()
