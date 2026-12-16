"""Drive the planner loop with a fake model and a fake accessibility layer."""
import unittest
from unittest import mock

from fakes import ARGS, FakeAX, FakeClient, Log, SilentIO, call

from macpilot import planner


@mock.patch("macpilot.planner.time.sleep", lambda s: None)
@mock.patch("macpilot.planner.fx.status", lambda *a, **k: None)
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

    def test_terminal_ui_is_never_sent(self):
        ax = FakeAX()
        ax.frontmost = lambda: "Code"
        self.assertNotIn("[1]", planner.ui_context(ax))


if __name__ == "__main__":
    unittest.main()
