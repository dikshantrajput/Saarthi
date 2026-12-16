"""What Saarthi says around a task, and the one useful thing after it.

- no acknowledgement for a task that ends in about a second (a rule or a recipe)
- the end line is about what the person wanted, never the app, site or click
- the speak policy: a visible task typed at the Mac is the chime and the screen; voice, the
  phone, answers, errors and long tasks are said
- follow-ups: from done (no extra model call), at most one, never for rules or recipes (except
  "What's next?" after "a few things"), not when the person is busy, and off when turned off
- a spoken "yes" to an offer becomes the offered task, which runs with the usual approvals
No OpenAI calls: the planner tests use a scripted fake model.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from fakes import ARGS, FakeAX, FakeClient, Log, SilentIO, call

from saarthi import narrator, voice
from saarthi.cli import build_parser
from saarthi.narrator import WHATS_NEXT, Narrator, final_line, pick_followup
from saarthi.planner import clean_followup, run_planner
from saarthi.remote.session import EventBus, RemoteIO, Runner
from saarthi.rules import Rule
from saarthi.tools import PLANNER_PROMPT, TOOLS

MAGNUS = ("Hey, Sathi, can you help me in few things like open a browser window and then search for "
          "Magnus Carlsen.")


def says(bus):
    return [(e["kind"], e["text"], e["important"]) for e in bus.since(0, 0) if e["type"] == "say"]


class Acknowledgement(unittest.TestCase):
    def setUp(self):
        self.bus = EventBus()
        self.n = Narrator(self.bus, watch=False)

    def test_a_quick_task_gets_no_ack_only_the_result(self):
        self.bus.publish("task_start", task="volume 100", via="voice", quick=True)
        self.bus.publish("task_end", task="volume 100", via="voice", spoken="Turned it all the way up.",
                         summary={"outcome": "finished", "route": "rules", "actions": 1, "model_calls": 0,
                                  "wall_secs": 0.05})
        self.assertEqual(says(self.bus), [("final", "Turned it all the way up.", True)])

    def test_the_ack_varies_and_never_repeats_in_a_row(self):
        seen = []
        for i in range(30):
            self.bus.publish("task_start", task=f"t{i}", via="voice")
            seen.append([e for e in self.bus.since(0, 0) if e["type"] == "say"][-1]["text"])
            self.bus.publish("task_end", task=f"t{i}", summary={"outcome": "stopped"})
        self.assertEqual(set(seen), set(narrator.ACK_LINES))
        self.assertTrue(all(a != b for a, b in zip(seen, seen[1:], strict=False)))

    def test_runner_marks_quick_tasks(self):
        bus = EventBus()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, io: {"outcome": "finished"},
                   lambda auto: RemoteIO(bus, auto, echo=False), quick=lambda t, a: "rules" if "volume" in t else None)
        r.narrator._watch = False
        for task in ("volume 100", "read my emails"):
            r.start(task, {"via": "voice"})
            r._thread.join(3)
        starts = [e["quick"] for e in bus.since(0, 0) if e["type"] == "task_start"]
        self.assertEqual(starts, [True, False])


class SpeakPolicy(unittest.TestCase):
    """One rule, decided here (final_line's `important`); the Mac and the phone apply their Speak
    setting on top: not important -> the chime and the screen, unless set to speak after every task."""

    def end(self, via, wall=3.0, **summary):
        return {"summary": {"outcome": "finished", "route": "planner", "actions": 1, "model_calls": 1,
                            "wall_secs": wall, **summary}, "spoken": "Here's Magnus Carlsen.", "via": via}

    def test_visible_task_typed_at_the_mac_is_the_screen(self):
        self.assertEqual(final_line(self.end("typed"), []), ("Here's Magnus Carlsen.", False))

    def test_said_when_asked_by_voice_from_the_phone_or_after_a_long_task(self):
        for via in ("voice", "phone", "phone-voice"):
            self.assertTrue(final_line(self.end(via), [])[1], via)
        self.assertTrue(final_line(self.end("typed", wall=25), [])[1])

    def test_answers_and_errors_are_always_said(self):
        self.assertTrue(final_line(self.end("typed", answer="- one"), [])[1])
        self.assertTrue(final_line({"summary": {"outcome": "error"}, "problem": "x", "via": "typed"}, [])[1])


class SpokenEnd(unittest.TestCase):
    def test_a_summary_naming_the_browser_falls_back(self):
        s = {"outcome": "finished", "route": "planner", "final_text": "Opened Chrome and searched for Magnus Carlsen."}
        self.assertEqual(voice.spoken_end(s, "search for Magnus Carlsen"), "Done.")
        s["final_text"] = "Here's Magnus Carlsen."
        self.assertEqual(voice.spoken_end(s, "search for Magnus Carlsen"), "Here's Magnus Carlsen.")

    def test_apps_the_task_worked_in_are_not_named_unless_asked(self):
        s = {"outcome": "finished", "route": "planner", "final_text": "Made the note in Notes."}
        self.assertEqual(voice.spoken_end(s, "make a note called Groceries", ["Notes"]), "Done.")
        self.assertEqual(voice.spoken_end(s, "open Notes and make a note", ["Notes"]), "Made the note in Notes.")

    def test_a_rule_says_its_own_line(self):
        s = {"outcome": "finished", "route": "rules", "final_text": "volume set to 100", "say": "All the way up."}
        self.assertEqual(voice.spoken_end(s), "All the way up.")
        self.assertEqual(voice.spoken_end({**s, "say": ""}), "Done.")   # never "volume set to 100"


class PickFollowup(unittest.TestCase):
    OFFER = {"outcome": "finished", "route": "planner", "followup": "Want me to open his latest game?",
             "followup_task": "Open Magnus Carlsen's latest game"}
    FACT = {"outcome": "finished", "route": "planner", "followup": "He's been world number one since 2011."}

    def test_offers_and_facts(self):
        self.assertEqual(pick_followup(self.OFFER, "on", False),
                         {"text": "Want me to open his latest game?", "task": "Open Magnus Carlsen's latest game",
                          "offer": True})
        self.assertEqual(pick_followup(self.FACT, "on", False),
                         {"text": "He's been world number one since 2011.", "task": None, "offer": False})

    def test_dropped_when_off_offers_only_busy_or_unfinished(self):
        self.assertIsNone(pick_followup(self.OFFER, "off", False))
        self.assertIsNone(pick_followup(self.FACT, "offers", False))
        self.assertIsNotNone(pick_followup(self.OFFER, "offers", False))
        self.assertIsNone(pick_followup(self.OFFER, "on", True))
        self.assertIsNone(pick_followup({**self.OFFER, "outcome": "error"}, "on", False))
        self.assertIsNone(pick_followup({**self.OFFER, "followup": ""}, "on", False))

    def test_never_for_rules_and_recipes_except_whats_next(self):
        self.assertIsNone(pick_followup({**self.OFFER, "route": "rules"}, "on", False))
        self.assertIsNone(pick_followup({**self.OFFER, "route": "recipe"}, "on", False))
        self.assertIsNone(pick_followup({**self.FACT, "route": "recipe", "followup": WHATS_NEXT}, "on", False))
        nxt = pick_followup({"outcome": "finished", "route": "rules", "followup": WHATS_NEXT}, "on", False)
        self.assertEqual(nxt, {"text": WHATS_NEXT, "task": None, "offer": True})


class NarratorSaysTheFollowup(unittest.TestCase):
    def test_after_the_result_with_its_importance(self):
        bus = EventBus()
        Narrator(bus, watch=False)
        bus.publish("task_start", task="search for Magnus Carlsen", via="voice", quick=False)
        bus.publish("task_end", task="t", via="voice", spoken="Here's Magnus Carlsen.",
                    summary={"outcome": "finished", "route": "planner", "actions": 1, "model_calls": 1, "wall_secs": 4},
                    followup={"text": "Want me to open his latest game?", "task": "x", "offer": True})
        evs = [e for e in bus.since(0, 0) if e["type"] == "say"]
        self.assertEqual([(e["kind"], e["text"]) for e in evs[1:]],
                         [("final", "Here's Magnus Carlsen."), ("followup", "Want me to open his latest game?")])
        self.assertTrue(evs[-1]["offer"])
        self.assertEqual(evs[-1]["important"], evs[-2]["important"])

    def test_the_setting_is_shared_and_checked(self):
        bus = EventBus()
        n = Narrator(bus, watch=False)
        self.assertTrue(n.command({"followups": "offers"})["ok"])
        self.assertEqual(n.state()["followups"], "offers")
        self.assertEqual([e["followups"] for e in bus.since(0, 0) if e["type"] == "talk"], ["offers"])
        self.assertFalse(n.command({"followups": "sometimes"})["ok"])


def runner(bus, result, quick=None):
    r = Runner(bus, lambda t, o: NS(), lambda t, a, io: dict(result), lambda auto: RemoteIO(bus, auto, echo=False),
               quick=quick)
    r.narrator._watch = False
    return r


def ends(bus):
    return [e for e in bus.since(0, 0) if e["type"] == "task_end"]


OFFER_RESULT = {"outcome": "finished", "route": "planner", "final_text": "Here's Magnus Carlsen.",
                "followup": "Want me to open his latest game?", "followup_task": "Open Magnus Carlsen's latest game"}


class RunnerFollowups(unittest.TestCase):
    def test_reaches_task_end_and_opens_an_offer(self):
        bus = EventBus()
        r = runner(bus, OFFER_RESULT)
        r.start("search for Magnus Carlsen", {"via": "voice"})
        r._thread.join(3)
        self.assertEqual(ends(bus)[-1]["followup"]["task"], "Open Magnus Carlsen's latest game")
        self.assertEqual(r.pending_offer()["task"], "Open Magnus Carlsen's latest game")

    def test_none_when_another_task_was_asked_within_five_seconds(self):
        bus = EventBus()
        release = threading.Event()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, io: (release.wait(3), dict(OFFER_RESULT))[1],
                   lambda auto: RemoteIO(bus, auto, echo=False))
        r.narrator._watch = False
        r.start("first", {})
        self.assertIsNotNone(r.start("second", {}))   # turned away while the first runs: they're busy
        release.set()
        r._thread.join(3)
        self.assertNotIn("followup", ends(bus)[-1])
        self.assertIsNone(r.pending_offer())
        r._asked_at = time.time() - 6                 # long enough ago: a follow-up is fine again
        r.start("third", {})
        r._thread.join(3)
        self.assertIn("followup", ends(bus)[-1])

    def test_none_when_a_task_is_waiting(self):
        bus = EventBus()
        release = threading.Event()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, io: (release.wait(3), dict(OFFER_RESULT))[1],
                   lambda auto: RemoteIO(bus, auto, echo=False))
        r.narrator._watch = False
        r.start("first", {})
        r.enqueue("next one", {})
        release.set()
        r._thread.join(3)
        self.assertNotIn("followup", ends(bus)[0])

    def test_none_when_turned_off(self):
        bus = EventBus()
        r = runner(bus, OFFER_RESULT)
        r.narrator.set_followups("off")
        r.start("search for Magnus Carlsen", {})
        r._thread.join(3)
        self.assertNotIn("followup", ends(bus)[-1])
        self.assertNotIn("followup", [e.get("kind") for e in bus.since(0, 0) if e["type"] == "say"])

    def test_a_new_task_clears_the_offer(self):
        bus = EventBus()
        r = Runner(bus, lambda t, o: NS(),
                   lambda t, a, io: dict(OFFER_RESULT) if "Magnus" in t else {"outcome": "finished"},
                   lambda auto: RemoteIO(bus, auto, echo=False))
        r.narrator._watch = False
        r.start("search for Magnus Carlsen", {})
        r._thread.join(3)
        self.assertIsNotNone(r.pending_offer())
        r.start("volume up", {})
        r._thread.join(3)
        self.assertIsNone(r.offer)


class YesToAnOffer(unittest.TestCase):
    def offered(self):
        bus = EventBus()
        r = runner(bus, OFFER_RESULT)
        r.start("search for Magnus Carlsen", {"via": "voice"})
        r._thread.join(3)
        return r, bus

    def test_yes_becomes_the_offered_task_and_runs_nothing_itself(self):
        r, bus = self.offered()
        out = voice.handle_utterance(r, "sure")
        self.assertEqual((out["action"], out["text"]), ("task", "Open Magnus Carlsen's latest game"))
        self.assertFalse(r.running)     # the front end shows it, then runs it like any other task
        self.assertEqual(voice.handle_utterance(r, "yes")["action"], "ignored")  # answered once

    def test_no_and_expiry(self):
        r, _ = self.offered()
        self.assertEqual(voice.handle_utterance(r, "no thanks")["action"], "ignored")
        self.assertIsNone(r.pending_offer())
        r, _ = self.offered()
        r.offer["until"] = time.time() - 1
        self.assertEqual(voice.handle_utterance(r, "yes")["action"], "ignored")

    def test_whats_next_has_no_task_to_run(self):
        bus = EventBus()
        r = runner(bus, {"outcome": "finished", "route": "rules", "say": "Here's Magnus Carlsen.",
                         "followup": WHATS_NEXT, "followup_task": None})
        r.start(MAGNUS, {"via": "voice"})
        r._thread.join(3)
        out = voice.handle_utterance(r, "yes")
        self.assertEqual((out["action"], out["spoken"]), ("ignored", "Sure, what next?"))

    def test_the_accepted_task_keeps_its_approvals(self):
        """A yes to an offer is not a yes to what that task then does: a risky step in it still
        needs a click, and a spoken yes to it is refused."""
        bus = EventBus()
        asked = {}

        def run(task, args, io):
            if task.startswith("Open"):
                asked["answer"] = io.confirm("run_shell(command='rm x')", "deletes files", "Delete x?")
                return {"outcome": "finished"}
            return dict(OFFER_RESULT)
        r = Runner(bus, lambda t, o: NS(), run, lambda auto: RemoteIO(bus, auto, approval_timeout=5, echo=False))
        r.narrator._watch = False
        r.start("search for Magnus Carlsen", {"via": "voice"})
        r._thread.join(3)
        accepted = voice.handle_utterance(r, "yes")
        r.start(accepted["text"], {"via": "voice", "auto": True})   # what the front end does after the countdown
        deadline = time.time() + 3
        while r.open_confirm() is None and time.time() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(r.open_confirm(), "auto mode must still ask for a risky step")
        self.assertEqual(voice.handle_utterance(r, "yes")["action"], "refused")
        self.assertNotIn("answer", asked)
        r.stop()
        r._thread.join(3)


@mock.patch("saarthi.pipeline.screen_locked", lambda: False)
class RulePath(unittest.TestCase):
    def run_rule(self, task):
        from saarthi.pipeline import run_task
        tmp = Path(tempfile.mkdtemp())
        args = build_parser().parse_args([task, "--runs-dir", str(tmp)])
        rule = Rule("open https://www.google.com/search?q=Magnus+Carlsen", lambda: (True, "opened ..."),
                    lines=("Here's Magnus Carlsen.",))
        with mock.patch("saarthi.rules.match_rule", lambda t: rule):
            return run_task(task, args, SilentIO())

    def test_my_sentence(self):
        s = self.run_rule(MAGNUS)
        self.assertEqual((s["route"], s["model_calls"], s["say"]), ("rules", 0, "Here's Magnus Carlsen."))
        self.assertLess(s["wall_secs"], 1)
        self.assertEqual((s["followup"], s["followup_task"]), (WHATS_NEXT, None))
        self.assertEqual(s["final_text"], "opened ...")   # the log keeps the label

    def test_one_thing_asked_no_followup(self):
        self.assertNotIn("followup", self.run_rule("search for Magnus Carlsen"))


class Planner(unittest.TestCase):
    """The planner's done carries summary and followup in the same reply: no extra model call."""

    def test_done_with_a_followup(self):
        client = FakeClient([[call("open_url", 1, url="https://www.google.com/search?q=Magnus+Carlsen", browser=None),
                              call("done", 2, summary="Here's Magnus Carlsen.", answer=None,
                                   followup="Want me to open his latest game?",
                                   followup_task="Open Magnus Carlsen's latest game on chess.com")]])
        with mock.patch("saarthi.tools.open_url", lambda u, b=None: (True, "opened")):
            outcome, text, stats = run_planner("search for Magnus Carlsen", ARGS, Log(), io=SilentIO(),
                                               client=client, ax=FakeAX())
        self.assertEqual((outcome, text, stats["model_calls"]), ("finished", "Here's Magnus Carlsen.", 1))
        self.assertEqual(stats["followup"], "Want me to open his latest game?")
        self.assertEqual(stats["followup_task"], "Open Magnus Carlsen's latest game on chess.com")

    def test_no_followup(self):
        client = FakeClient([[call("done", 1, summary="Dark mode's off.", answer=None, followup=None,
                                   followup_task=None)]])
        _, _, stats = run_planner("dark mode off", ARGS, Log(), io=SilentIO(), client=client, ax=FakeAX())
        self.assertEqual((stats["followup"], stats["followup_task"]), ("", None))

    def test_clean_followup(self):
        self.assertEqual(clean_followup("He's been world number one since 2011.", "ignored"),
                         ("He's been world number one since 2011.", None))  # a fact runs nothing
        self.assertEqual(clean_followup(" ".join(["word"] * 16) + "?", "x"), ("", None))  # chatter: dropped
        self.assertEqual(clean_followup(None, None), ("", None))

    def test_schema_and_prompt(self):
        done = next(t for t in TOOLS if t["name"] == "done")
        props = done["parameters"]["properties"]
        self.assertEqual(set(done["parameters"]["required"]), {"summary", "answer", "followup", "followup_task", "resolved_task"})
        self.assertIn("Never name apps, browsers, sites, menus or clicks", props["summary"]["description"])
        self.assertIn("At most 8 words", props["summary"]["description"])
        self.assertIn("at most 15 words", props["followup"]["description"])
        self.assertIn("\"Here's Magnus Carlsen.\"  /  \"Opened Chrome and searched for Magnus Carlsen.\"",
                      PLANNER_PROMPT)
        self.assertIn("What's next?", PLANNER_PROMPT)


if __name__ == "__main__":
    unittest.main()
