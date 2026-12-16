"""The narrator: what Saarthi says while a task runs (fake clock, real event bus, no threads)."""
import threading
import unittest
from types import SimpleNamespace as NS

from saarthi import narrator
from saarthi.narrator import Narrator, final_line
from saarthi.remote.session import EventBus, RemoteIO, Runner

EMAILS = ("- **Amagi**: Postal ballot notice. Vote by Friday.\n"
          "- **HDFC Bank**: Card statement for November.\n"
          "- **Priya Shah**: Dinner on Friday? Asks if 8 pm works.")


class OnItFirst:
    """A stand-in for random: "On it." when it may be picked, else the first choice."""
    def choice(self, xs):
        return "On it." if "On it." in xs else xs[0]


class Base(unittest.TestCase):
    level = "normal"

    def setUp(self):
        self.now = [1000.0]
        self.bus = EventBus()
        self.n = Narrator(self.bus, clock=lambda: self.now[0], level=self.level, watch=False, rng=OnItFirst())

    def at(self, secs: float) -> None:
        """Move the clock to `secs` after the task started, and let the narrator look at it."""
        self.now[0] = 1000.0 + secs
        self.n.tick()

    def pub(self, secs: float, type_: str, **data) -> None:
        self.now[0] = 1000.0 + secs
        self.bus.publish(type_, **data)

    def start(self, via: str = "typed") -> None:
        self.pub(0, "task_start", task="read my first 3 unread emails and tell me", via=via)

    def said(self, kind: str | None = None) -> list[tuple[float, str, str]]:
        return [(round(e["_t"], 1), e["kind"], e["text"]) for e in self._says() if kind in (None, e["kind"])]

    def _says(self):
        out = []
        for e in self.bus.since(0, 0):
            if e["type"] == "say":
                out.append({**e, "_t": e.get("_t", 0)})
        return out

    def setup_clock_stamps(self):
        """Stamp every say event with the fake time it was published at."""
        orig = self.bus.publish

        def stamped(type_, **data):
            if type_ == "say":
                data["_t"] = self.now[0] - 1000.0
            return orig(type_, **data)
        self.bus.publish = stamped


class Throttle(Base):
    def setUp(self):
        super().setUp()
        self.setup_clock_stamps()

    def test_scenario_a_reads_like_a_conversation(self):
        """read my first 3 unread emails: milestones, then findings as they're read, then a final
        line that doesn't repeat them."""
        self.start(via="voice")
        self.pub(3, "step", n=1, text="Opening your unread emails in Gmail", state="run", app="Gmail", phase=True)
        self.pub(4, "step", n=1, state="ok", text="")
        for s in range(4, 16):
            self.at(s)
        self.pub(16, "tell", kind="milestone", text="Found 3 unread")
        for s in range(16, 25):
            self.at(s)
        self.pub(28, "tell", kind="finding", text="First one's from Amagi, about a postal ballot")
        for s in range(28, 40):
            self.at(s)
        self.pub(40, "tell", kind="finding", text="Second is your HDFC card statement")
        self.pub(52, "tell", kind="finding", text="Third, Priya asks if dinner at 8 works")
        self.pub(70, "task_end", task="t", via="voice",
                 summary={"outcome": "finished", "answer": EMAILS, "actions": 6, "model_calls": 5, "wall_secs": 70},
                 said_findings=self.n.said_findings())
        self.assertEqual(self.said(), [
            (0, "ack", "On it."),          # the step "Opening your unread emails in Gmail" is shown, never said
            (16, "milestone", "Found 3 unread."),
            (28, "finding", "First one's from Amagi, about a postal ballot."),
            (31, "long", narrator.LONG_LINE),  # 3 s after the finding
            (40, "finding", "Second is your HDFC card statement."),
            (52, "finding", "Third, Priya asks if dinner at 8 works."),
            (70, "final", "That's all three; the full text is on screen."),
        ])

    def test_at_most_one_milestone_per_gap_and_the_newer_one_wins(self):
        self.start()
        self.at(7)
        self.pub(7, "tell", kind="milestone", text="Getting your inbox")
        self.pub(8, "tell", kind="milestone", text="Found 3 unread")       # within the gap: waits
        self.pub(12, "tell", kind="milestone", text="Opening the first one")  # replaces the waiting one
        for s in range(12, 18):
            self.at(s)
        self.assertEqual(self.said("milestone"), [(7, "milestone", "Getting your inbox."),
                                                  (17, "milestone", "Opening the first one.")])

    def test_a_milestone_that_waited_too_long_is_dropped(self):
        self.start()
        self.pub(7, "tell", kind="finding", text="First one's from Amagi")   # said at once
        self.pub(8, "tell", kind="milestone", text="Opening the second email")
        self.pub(9, "tell", kind="finding", text="Second is the HDFC statement")  # beats the milestone
        for s in range(9, 40):
            self.at(s)
        kinds = [k for _, k, _ in self.said() if k != "ack"]
        self.assertNotIn("milestone", kinds)        # replaced by the finding, never said later
        self.assertEqual(self.said("finding")[1], (10, "finding", "Second is the HDFC statement."))

    def test_findings_beat_milestones(self):
        self.start()
        self.pub(7, "tell", kind="milestone", text="Getting your inbox")       # said
        self.pub(8, "tell", kind="finding", text="First one's from Amagi")  # waits 3 s, not 10
        self.pub(9, "tell", kind="milestone", text="Opening the next one")  # can't push the finding out
        for s in range(9, 12):
            self.at(s)
        self.assertEqual(self.said()[1:], [(7, "milestone", "Getting your inbox."),
                                           (10, "finding", "First one's from Amagi.")])

    def test_steps_are_never_said(self):
        """Per-step lines are how, not what: in the step list only, however long the silence."""
        self.pub(0, "task_start", task="search for Magnus Carlsen", via="voice")
        self.pub(1, "step", n=1, text="Opening google.com in Google Chrome", state="run", app="Google Chrome",
                 phase=True)
        self.pub(1.5, "step", n=1, text="", state="ok")
        self.pub(12, "step", n=2, text="Reading the text in Chrome", state="run", phase=True)
        self.pub(12.5, "step", n=2, text="", state="ok")
        self.pub(25, "step", n=3, text="Pressing “Next”", state="run", phase=True)
        for s in range(12, 30):
            self.at(s)
        self.assertEqual([k for _, k, _ in self.said()], ["ack"])

    def test_a_milestone_naming_an_app_they_did_not_name_is_shown_not_said(self):
        self.pub(0, "task_start", task="read my unread emails", via="voice")
        self.pub(1, "step", n=1, text="Opening your unread emails", state="run", app="Gmail")
        self.pub(7, "tell", kind="milestone", text="Opening Gmail in Chrome")
        self.pub(8, "tell", kind="milestone", text="Clicking the search field")
        for s in range(8, 20):
            self.at(s)
        self.assertEqual(self.said("milestone"), [])
        self.assertEqual(len([e for e in self.bus.since(0, 0) if e["type"] == "tell" and e["kind"] == "milestone"]),
                         2)  # still on screen
        # they named Gmail: then it's their words, and fine
        self.pub(20, "task_end", task="t", summary={"outcome": "stopped"})
        self.pub(30, "task_start", task="open gmail and read my unread emails", via="voice")
        self.pub(37, "tell", kind="milestone", text="Opening Gmail")
        self.at(38)
        self.assertEqual(self.said("milestone"), [(37, "milestone", "Opening Gmail.")])

    def test_the_long_task_line_comes_once(self):
        self.start()
        for s in range(0, 90):
            self.at(s)
        self.assertEqual(self.said("long"), [(30, "long", narrator.LONG_LINE)])
        self.assertEqual([e["text"] for e in self.bus.since(0, 0) if e["type"] == "tell"], [narrator.LONG_LINE])

    def test_a_slow_step_is_said_once_in_goal_terms(self):
        self.start()
        self.pub(1, "step", n=1, text="Opening Gmail", state="run", app="Gmail")
        for s in range(1, 20):
            self.at(s)
        self.assertEqual(self.said("slow"), [(7, "slow", "Still on it.")])   # no milestone yet: no goal to name
        self.pub(20, "tell", kind="milestone", text="Getting your inbox")
        self.pub(21, "step", n=2, text="Opening the next email", state="run", app="Gmail")
        self.pub(22, "step", n=3, text="Working on the screen", state="run", long_step=True)
        for s in range(22, 45):
            self.at(s)
        self.assertEqual(len(self.said("slow")), 1)   # once per task; never for the screen route's step
        self.assertEqual(narrator.slow_line("Getting your inbox"), "Still getting your inbox…")
        self.assertEqual(narrator.slow_line("Get your inbox"), "Still getting your inbox…")
        self.assertEqual(narrator.slow_line("Found 3 unread"), "Still on it.")
        self.assertEqual(narrator.slow_line(None), "Still on it.")

class ShortTasks(Base):
    def test_a_rule_task_gets_the_chime_and_the_result_only(self):
        self.pub(0, "task_start", task="volume 30", via="voice")
        self.pub(0.01, "step", n=1, text="Setting the volume to 30", state="run")
        self.pub(0.05, "step", n=1, text="", state="ok")
        self.pub(0.06, "task_end", task="volume 30", via="voice", spoken="Volume set to 30.",
                 summary={"outcome": "finished", "actions": 1, "model_calls": 0, "wall_secs": 0.06})
        self.at(1)
        says = [(e["kind"], e["text"], e["important"]) for e in self.bus.since(0, 0) if e["type"] == "say"]
        self.assertEqual(says, [("ack", "On it.", True), ("final", "Volume set to 30.", True)])

    def test_a_short_planner_task_says_no_milestones(self):
        self.pub(0, "task_start", task="make a note called Groceries", via="typed")
        self.pub(3, "step", n=1, text="Opening Notes", state="run", app="Notes", phase=True)
        self.at(4)
        self.pub(4.5, "step", n=1, text="", state="ok")
        self.at(5)
        self.pub(5.5, "task_end", task="t", via="typed", spoken="Made a note called Groceries.",
                 summary={"outcome": "finished", "actions": 2, "model_calls": 1, "wall_secs": 5.5})
        self.at(7)
        says = [(e["kind"], e["text"], e["important"]) for e in self.bus.since(0, 0) if e["type"] == "say"]
        # typed: the ack is a chime (no words); a quick plain result is optional (on screen already)
        self.assertEqual(says, [("ack", "", True), ("final", "Made a note called Groceries.", False)])


class Quiet(Base):
    level = "quiet"

    def test_quiet_says_only_approvals_errors_and_the_result(self):
        self.pub(0, "task_start", task="t", via="voice")
        self.pub(7, "tell", kind="milestone", text="Getting your inbox")
        self.pub(9, "tell", kind="finding", text="First one's from Amagi")
        self.pub(10, "step", n=1, text="Opening Gmail", state="run", app="Gmail", phase=True)
        for s in range(10, 45):
            self.at(s)
        self.pub(45, "confirm", pending="confirm-1", intent="Send the reply to Priya?", spoken="Send the reply? Say yes or no.")
        self.pub(50, "task_end", task="t", via="voice", spoken="That didn't work.", problem="x",
                 summary={"outcome": "error"}, said_findings=self.n.said_findings())
        says = [(e["kind"], e["text"]) for e in self.bus.since(0, 0) if e["type"] == "say"]
        self.assertEqual(says, [("ack", ""), ("approval", "Send the reply? Say yes or no."),
                                ("final", "That didn't work.")])
        shown = [e["kind"] for e in self.bus.since(0, 0) if e["type"] == "tell"]
        self.assertEqual(sorted(set(shown)), ["finding", "long", "milestone", "slow"])  # visuals still update


class Silence(Base):
    def test_nothing_is_said_while_the_person_talks_and_stale_lines_never_come_back(self):
        self.start(via="voice")
        self.pub(7, "tell", kind="milestone", text="Getting your inbox")        # said
        self.pub(8, "tell", kind="milestone", text="Found 3 unread")       # waiting for the gap
        self.now[0] = 1009
        self.n.command({"talking": True})                                 # they start talking
        self.pub(10, "tell", kind="finding", text="First one's from Amagi")  # shown, not said
        for s in range(10, 20):
            self.at(s)
        self.n.command({"talking": False})
        for s in range(20, 29):
            self.at(s)
        texts = [t for _, _, t in self.said()]
        self.assertEqual(texts, ["On it.", "Getting your inbox."])            # nothing resumed later
        self.assertEqual([e["type"] for e in self.bus.since(0, 0)].count("say_clear"), 1)
        # the finding that couldn't be said is in the final line instead
        self.pub(30, "task_end", task="t", via="voice", said_findings=self.n.said_findings(),
                 summary={"outcome": "finished", "answer": EMAILS, "actions": 4, "model_calls": 3})
        self.assertTrue(self.said("final")[0][2].startswith("Amagi: Postal ballot notice."))

    def test_talking_wears_off_if_the_front_end_never_says_it_stopped(self):
        self.start()
        self.n.command({"talking": True})
        self.assertTrue(self.n.hushed())
        self.now[0] += narrator.TALKING_MAX_SECS + 1
        self.assertFalse(self.n.hushed())

    def test_another_app_on_the_mic_means_no_sound_at_all(self):
        self.n.command({"mic_busy": True})                                 # a Meet call
        self.pub(0, "task_start", task="t", via="typed")
        self.pub(7, "tell", kind="milestone", text="Getting your inbox")
        self.pub(8, "confirm", pending="confirm-1", intent="Open Safari?", spoken="Open Safari? Say yes or no.")
        for s in range(8, 40):
            self.at(s)
        self.pub(40, "task_end", task="t", via="typed", spoken="Done.", summary={"outcome": "finished", "wall_secs": 40})
        self.assertEqual(self.said(), [])                                  # not even the chime
        self.assertIn("milestone", [e["kind"] for e in self.bus.since(0, 0) if e["type"] == "tell"])
        self.n.command({"mic_busy": False})
        self.assertFalse(self.n.hushed())

    def test_an_approval_is_said_at_once_and_drops_the_waiting_line(self):
        self.start()
        self.pub(7, "tell", kind="milestone", text="Getting your inbox")
        self.pub(8, "tell", kind="milestone", text="Writing the reply")    # waiting
        self.pub(9, "confirm", pending="confirm-1", intent="Send the reply?", spoken="Send the reply? Say yes or no.")
        for s in range(9, 25):
            self.at(s)
        self.assertEqual([k for _, k, _ in self.said()], ["ack", "milestone", "approval"])

    def test_esc_and_stop_clear_what_was_waiting(self):
        self.start()
        self.pub(7, "tell", kind="milestone", text="Getting your inbox")
        self.pub(8, "tell", kind="milestone", text="Found 3 unread")
        self.n.command({"clear": True})
        for s in range(8, 25):
            self.at(s)
        self.assertEqual([t for _, _, t in self.said()], ["", "Getting your inbox."])
        self.assertIn("say_clear", [e["type"] for e in self.bus.since(0, 0)])

    def test_talk_level_is_shared_and_checked(self):
        self.assertTrue(self.n.command({"level": "chatty"})["ok"])
        self.assertEqual([e["level"] for e in self.bus.since(0, 0) if e["type"] == "talk"], ["chatty"])
        self.assertFalse(self.n.command({"level": "loud"})["ok"])


class Chatty(Base):
    level = "chatty"

    def test_chatty_talks_sooner_and_more_often(self):
        self.start()
        self.pub(1, "tell", kind="milestone", text="Getting your inbox")
        for s in range(1, 8):
            self.at(s)
        self.pub(8, "tell", kind="milestone", text="Found 3 unread")
        for s in range(8, 12):
            self.at(s)
        self.assertEqual([(t, x) for t, _, x in self.said("milestone")], [(4, "Getting your inbox."), (10, "Found 3 unread.")])

    def setUp(self):
        super().setUp()
        self.setup_clock_stamps()


class FinalLine(unittest.TestCase):
    def end(self, **summary):
        return {"summary": {"outcome": "finished", **summary}, "spoken": "Read your unread emails.",
                "spoken_answer": "Amagi: Postal ballot notice. HDFC Bank: Card statement. Priya Shah: Dinner."}

    def test_nothing_said_yet_reads_the_answer(self):
        text, important = final_line(self.end(answer=EMAILS), [])
        self.assertEqual((text, important), ("Amagi: Postal ballot notice. HDFC Bank: Card statement. Priya Shah: Dinner.", True))

    def test_all_said(self):
        self.assertEqual(final_line(self.end(answer=EMAILS), ["a", "b", "c"])[0],
                         "That's all three; the full text is on screen.")
        self.assertEqual(final_line(self.end(answer="- one\n- two"), ["a", "b"])[0], "That's both; the full text is on screen.")

    def test_some_said_says_only_the_rest(self):
        text = final_line(self.end(answer=EMAILS), ["a"])[0]
        self.assertTrue(text.startswith("And 2 more: HDFC Bank: Card statement for November."), text)
        self.assertNotIn("Amagi", text)
        self.assertTrue(text.endswith("on screen."))

    def test_the_unsaid_finding_is_the_one_said_at_the_end(self):
        ev = {**self.end(answer=EMAILS), "findings": ["Amagi", "HDFC", "Priya"]}
        text = final_line(ev, ["HDFC", "Priya"])[0]   # the first came while they were talking
        self.assertTrue(text.startswith("And one more: Amagi: Postal ballot notice."), text)

    def test_a_paragraph_answer(self):
        self.assertEqual(final_line(self.end(answer="It will rain at 4 pm."), ["Rain at 4"])[0],
                         "That's everything; the full answer is on screen.")

    def test_stopped_says_nothing_and_errors_always_speak(self):
        self.assertEqual(final_line({"summary": {"outcome": "stopped"}}, [])[0], "")
        self.assertEqual(final_line({"summary": {"outcome": "error"}, "problem": "No key.", "fix": "Add one."}, []),
                         ("No key. Add one.", True))


class RunnerWiring(unittest.TestCase):
    def test_runner_passes_via_and_the_findings_already_said(self):
        bus = EventBus()
        release = threading.Event()

        def task(t, args, io):
            io.tell("First one's from Amagi", "finding")
            release.wait(3)
            return {"outcome": "finished", "answer": EMAILS}
        r = Runner(bus, lambda t, o: NS(), task, lambda auto: RemoteIO(bus, auto, echo=False))
        r.narrator._watch = False
        r.start("read my emails", {"via": "voice"})
        release.set()
        r._thread.join(3)
        events = bus.since(0, 0)
        start = next(e for e in events if e["type"] == "task_start")
        end = next(e for e in events if e["type"] == "task_end")
        self.assertEqual((start["via"], end["via"]), ("voice", "voice"))
        self.assertEqual(end["said_findings"], ["First one's from Amagi."])  # said at once: nothing before it
        final = [e for e in events if e["type"] == "say" and e["kind"] == "final"]
        self.assertEqual(final[0]["text"][:10], "And 2 more")

    def test_stop_clears_what_is_waiting(self):
        bus = EventBus()
        release = threading.Event()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, io: (release.wait(3), {})[1],
                   lambda auto: RemoteIO(bus, auto, echo=False))
        r.narrator._watch = False
        r.start("x", {})
        self.assertTrue(r.stop())
        release.set()
        r._thread.join(3)
        self.assertIn("say_clear", [e["type"] for e in bus.since(0, 0)])


if __name__ == "__main__":
    unittest.main()
