"""Answers: a question task's answer reaches the summary, results.jsonl, the task_end event and
the bridge; it is read aloud in short; and such a run is never saved as a recipe."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from fakes import FakeAX, SilentIO

from saarthi import voice
from saarthi.bridge import Bridge
from saarthi.cli import build_parser
from saarthi.remote.session import EventBus, RemoteIO, Runner

EMAILS = ("Your first 3 unread emails:\n"
          "- **Amagi Media Labs**: Notice of Postal Ballot. Shareholders can vote online until Jan 10.\n"
          "- **LinkedIn**: Parul Anil commented on a post.\n"
          "- **Facebook**: Simran Pruthi is a new friend suggestion.")


def planner_stats(answer: str, steps=None) -> dict:
    return dict(model_calls=2, actions=3, model_secs=4.0, action_secs=2.0, input=900, output=80, failed=0,
                steps=steps if steps is not None else [{"tool": "open_url", "args": {"url": "https://x"}}],
                answer=answer, warnings=[])


@mock.patch("saarthi.pipeline.screen_locked", lambda: False)
@mock.patch("saarthi.keyboard.require_accessibility", lambda: None)
@mock.patch("saarthi.accessibility.AX", FakeAX)
class Pipeline(unittest.TestCase):
    def run_task(self, task, planner_result, *flags):
        from saarthi.pipeline import run_task
        tmp = Path(tempfile.mkdtemp())
        args = build_parser().parse_args([task, "--no-screen", "--runs-dir", str(tmp), *flags])
        sio = SilentIO()
        with mock.patch("saarthi.planner.run_planner", lambda *a, **k: planner_result):
            summary = run_task(task, args, sio)
        return summary, tmp, sio

    def test_answer_reaches_the_summary_and_results_jsonl(self):
        task = "read my first 3 unread emails and tell me"
        summary, runs, sio = self.run_task(task, ("finished", "Read your first three unread emails.",
                                                  planner_stats(EMAILS)))
        self.assertEqual(summary["answer"], EMAILS)
        self.assertEqual(summary["screenshots"], 0)
        line = json.loads((runs / "results.jsonl").read_text().splitlines()[-1])
        self.assertEqual(line["answer"], EMAILS)
        self.assertIn("\nAnswer:\n" + EMAILS, sio.lines)          # the terminal shows it too
        # replaying the steps could never answer again: no recipe
        self.assertFalse((runs / "recipes.json").exists())

    def test_a_task_without_an_answer_is_still_saved_as_a_recipe(self):
        with mock.patch("saarthi.rules.open_app", lambda n: (False, "no such app")):   # never launch one for real
            summary, runs, _ = self.run_task("open the q3 report", ("finished", "Opened it.", planner_stats("")))
        self.assertEqual(summary["answer"], "")
        self.assertIn("open the q3 report", (runs / "recipes.json").read_text())

    def test_dry_run_keeps_the_answer(self):
        summary, _, sio = self.run_task("what is on my screen", ("finished", "Read it.", planner_stats("- a")),
                                        "--dry-run")
        self.assertEqual((summary["outcome"], summary["answer"]), ("dry-run", "- a"))

    def test_an_unfinished_run_has_no_answer(self):
        summary, _, _ = self.run_task("tell me x", ("max_steps", "", planner_stats("- half")))
        self.assertEqual(summary["answer"], "")


class Events(unittest.TestCase):
    def test_task_end_carries_the_answer_and_its_spoken_form(self):
        bus = EventBus()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, i: {"outcome": "finished", "route": "planner",
                                                             "final_text": "Read them.", "answer": EMAILS,
                                                             "screenshots": 0, "wall_secs": 9.5},
                   lambda auto: RemoteIO(bus, auto, echo=False))
        r.start("read my emails", {})
        r._thread.join(3)
        end = next(e for e in bus.since(0, 0) if e["type"] == "task_end")
        self.assertEqual(end["summary"]["answer"], EMAILS)
        self.assertEqual(end["summary"]["screenshots"], 0)
        self.assertEqual(end["spoken"], "Read them.")
        self.assertTrue(end["spoken_answer"].startswith("Your first 3 unread emails: Amagi Media Labs"))

    def test_bridge_forwards_it_to_the_app(self):
        out = io.StringIO()
        b = Bridge(out, run_task=lambda t, a, i: {"outcome": "finished", "answer": "- 42"},
                   make_args=lambda t, o: NS(), runs_dir=Path(tempfile.mkdtemp()), permissions_fn=lambda: {})
        b.serve(iter(['{"cmd": "run", "task": "what is the answer"}']))
        b.runner._thread and b.runner._thread.join(3)
        events = [json.loads(x) for x in out.getvalue().splitlines()]
        end = next(e for e in events if e["type"] == "task_end")
        self.assertEqual((end["summary"]["answer"], end["spoken_answer"]), ("- 42", "42."))


class Spoken(unittest.TestCase):
    def test_three_items_then_the_rest_is_on_screen(self):
        s = voice.spoken_answer("- one\n- two\n- three\n- four")
        self.assertEqual(s, "one. two. three. The rest is on screen.")
        self.assertNotIn("rest", voice.spoken_answer("- one\n- two"))

    def test_no_markdown_is_read_out(self):
        s = voice.spoken_answer("## Mail\n- **Rahul**: see [the doc](https://x.y/z) and `report.pdf`")
        self.assertEqual(s, "Mail Rahul: see the doc and report.pdf.")

    def test_long_items_and_paragraphs_are_cut(self):
        s = voice.spoken_answer("- " + "word " * 80)
        self.assertTrue(s.endswith("The rest is on screen.") and len(s) < 200)
        para = "First sentence here. " + "Another fairly long sentence goes on. " * 20
        self.assertTrue(voice.spoken_answer(para).endswith("The rest is on screen."))
        self.assertEqual(voice.spoken_answer("Wi-Fi is on."), "Wi-Fi is on.")


if __name__ == "__main__":
    unittest.main()
