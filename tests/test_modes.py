"""Modes (Fast, Show me, Screen control), showing results where the work happened, the calendar tool,
Automation refusals, and the phone's own mode. The acceptance scenarios, end to end through
pipeline.run_task with a scripted fake model, a fake calendar, a fake screen route and a fake
AppleScript runner. Nothing touches the Mac and no model is called."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from fake_calendar import FakeCalendar
from fakes import ARGS, FakeAX, FakeClient, Log, SilentIO, call
from PIL import Image

from saarthi import automation, calendar_kit, choices, modes, planner
from saarthi.cli import build_parser
from saarthi.conversation import Conversation
from saarthi.memory import Memory
from saarthi.remote import server as srvmod
from saarthi.remote.auth import Auth
from saarthi.remote.session import EventBus, RemoteIO, Runner
from saarthi.runlog import RunLog

TODAY_NOON = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).isoformat(timespec="minutes")
TODAY_THREE = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0).isoformat(timespec="minutes")


def done(i, summary="Done.", answer=None, followup=None, followup_task=None, resolved_task=None):
    return call("done", i, summary=summary, answer=answer, followup=followup, followup_task=followup_task,
                resolved_task=resolved_task)


class IO(SilentIO):
    """SilentIO that also records permission and mode notes, like RemoteIO publishes them."""

    def __init__(self):
        super().__init__()
        self.permissions, self.modes = [], []

    def permission(self, app, state):
        self.permissions.append((app, state))

    def mode(self, mode, source):
        self.modes.append((mode, source))


class World:
    """One engine: conversation, memory, fake model, fake calendar, fake screen route, fake tools."""

    def __init__(self, calendar_fact: str | None = "apple"):
        self.tmp = Path(tempfile.mkdtemp())
        self.conv = Conversation()
        self.memory = Memory(self.tmp / "memory.json")
        if calendar_fact:
            self.memory.add(choices.FACTS[calendar_fact])
        self.calendar = FakeCalendar()
        self.client = FakeClient([])
        self.executed: list = []
        self.opened: list = []          # every URL opened, by any route
        self.screen_runs: list = []
        self.script_result = (True, "Success (no output)")
        self.automation = "allowed"
        self.screen_ok, self.ax_ok = True, True
        self.failing: set[str] = set()   # tools that fail (a UI step that didn't work)

    def reply(self, *calls):
        self.client.replies.append(list(calls))

    def args(self, task, mode=None, extra=()):
        argv = [task, "--auto", "--runs-dir", str(self.tmp / "runs"), *extra]
        if mode:
            argv += ["--mode", mode]
        a = build_parser().parse_args(argv)
        a.conversation, a.memory, a.via, a.calendar = self.conv, self.memory, "typed", self.calendar
        return a

    def patches(self):
        real = planner.run_planner

        def run_planner(task, args, log, io=None, ax=None, context=""):
            return real(task, args, log, io=io, client=self.client, ax=ax, looker=NS(last=None), context=context)

        def execute_tool(name, a, ax):
            self.executed.append((name, a))
            if name in self.failing:
                return False, f"element [{a.get('id')}] is gone (UI changed)"
            if name == "run_applescript":
                return self.script_result
            if name == "open_url":
                self.opened.append(a["url"])
            return True, f"ran {name}"

        def run_screen(task, args, log, io):
            self.screen_runs.append((task, args.mode))
            return "finished", "Done on screen.", dict(model_calls=4, actions=6, model_secs=1.0, input=1, output=1)

        def opener(u, b=None):
            self.opened.append(u)
            return True, f"opened {u}"

        return [mock.patch("saarthi.pipeline.screen_locked", lambda: False),
                mock.patch("saarthi.keyboard.require_accessibility", lambda: None),
                mock.patch("saarthi.keyboard.accessibility_works", lambda: self.ax_ok),
                mock.patch("saarthi.pipeline.screen_recording_allowed", lambda: self.screen_ok),
                mock.patch("saarthi.accessibility.AX", FakeAX),
                mock.patch("saarthi.planner.run_planner", run_planner),
                mock.patch("saarthi.planner.execute_tool", execute_tool),
                mock.patch("saarthi.planner.time.sleep", lambda s: None),
                mock.patch("saarthi.planner.fx.status", lambda *a, **k: None),
                mock.patch("saarthi.planner._point_at", lambda ax, i: self.executed.append(("point_at", i))),
                mock.patch("saarthi.automation.state", lambda app, checker=None: self.automation),
                mock.patch("saarthi.screen_openai.run_screen_openai", run_screen),
                mock.patch("saarthi.reveal.open_url", opener),
                mock.patch("saarthi.tools.open_url", opener),
                mock.patch("saarthi.rules.open_url", opener),
                mock.patch("saarthi.rules.osascript", lambda s, timeout=30: (True, "40,30"))]

    def run(self, task, mode=None, io=None, extra=(), more=()):
        from saarthi.pipeline import run_task
        io = io or IO()
        ps = self.patches() + list(more)
        for p in ps:
            p.start()
        try:
            return run_task(task, self.args(task, mode, extra), io)
        finally:
            for p in reversed(ps):
                p.stop()

    def instructions(self, n=-1) -> str:
        return self.client.requests[n]["instructions"]

    def google(self) -> list:
        return [u for u in self.opened if "google.com" in u]


# ---- scenario 1 and 2: Fast mode adds in the background, then shows it in Calendar --------------- #

class RevealInTheSameApp(unittest.TestCase):
    def test_scenario_1_added_in_the_background_then_shown_in_calendar(self):
        w = World()
        w.reply(call("calendar", 1, action="create", title="Meeting", start=TODAY_NOON, minutes=None, end=None,
                     day=None, query=None, id=None, calendar=None, intent="Add a meeting today at noon"),
                done(2, "Your meeting is set for noon."))
        s = w.run("add a meeting today at 12")
        self.assertEqual((s["route"], s["outcome"], s["mode"]), ("planner", "finished", "fast"))
        self.assertEqual(w.calendar.shown, [("event", "EV1")])       # Calendar.app opens on the event
        self.assertEqual(w.google(), [])                              # never Google Calendar
        self.assertEqual(s["final_text"], "Added — 12:00 today.")
        self.assertEqual(s["say"], "Added — 12:00 today.")
        self.assertNotIn("run_applescript", [n for n, _ in w.executed])
        self.assertEqual(w.client.requests.__len__(), 1)               # one model call
        self.assertTrue(s["receipt"].startswith("Fast · "))

    def test_scenario_2_show_it_to_me_opens_the_same_app_with_no_model_call(self):
        w = World()
        w.reply(call("calendar", 1, action="create", title="Meeting", start=TODAY_NOON, minutes=None, end=None,
                     day=None, query=None, id=None, calendar=None, intent="Add a meeting"),
                done(2, "Set."))
        w.run("add a meeting today at 12")
        s = w.run("Can you please show me as well, like please open the calendar and then show it to me.")
        self.assertEqual((s["route"], s["model_calls"]), ("reveal", 0))
        self.assertEqual(w.calendar.shown, [("event", "EV1"), ("event", "EV1")])
        self.assertEqual(w.google(), [])
        self.assertEqual(len(w.client.requests), 1)   # no second model call
        self.assertEqual(s["resolved_task"], "Show it in Calendar")

    def test_naming_another_service_is_not_a_reveal(self):
        target = {"kind": "event", "app": "Calendar", "event": {"id": "EV1"}}
        self.assertFalse(choices.wants_to_see("show it in Google Calendar", target))
        self.assertFalse(choices.wants_to_see("open it and delete it", target))
        self.assertFalse(choices.wants_to_see("show me my unread emails", target))
        self.assertTrue(choices.wants_to_see("show it to me", target))
        self.assertTrue(choices.wants_to_see("open the calendar", target))
        self.assertTrue(choices.wants_to_see("show it in apple calendar", target))
        self.assertFalse(choices.wants_to_see("show it to me", None))

    def test_move_by_id_and_the_planner_prompt_keeps_the_service(self):
        w = World()
        w.reply(call("calendar", 1, action="create", title="Meeting", start=TODAY_NOON, minutes=None, end=None,
                     day=None, query=None, id=None, calendar=None, intent="Add"), done(2))
        w.run("add a meeting today at 12")
        w.reply(call("calendar", 3, action="move", id="EV1", start=TODAY_THREE, title=None, minutes=None, end=None,
                     day=None, query=None, calendar=None, intent="Move it to three"),
                done(4, "It's at three now.", resolved_task="Move today's noon meeting to 3 pm"))
        s = w.run("Hey Sarthi, can you switch that meeting to three?")
        self.assertIn("(id EV1)", "\n".join(str(i.get("content")) for i in w.client.requests[1]["input"]
                                            if isinstance(i, dict)))          # the id from the last turn
        self.assertEqual(w.calendar.events["EV1"]["start"], TODAY_THREE)
        self.assertEqual(s["final_text"], "Moved — 15:00 today.")
        self.assertNotIn("no_answer", s.get("warnings", []))                   # an action, not a question
        prompt = w.instructions()
        self.assertIn("Never switch services unless the user named the other one", prompt)
        self.assertIn("call reveal in the same reply as done", prompt)

    def test_reveal_tool_shows_a_file_in_finder_and_a_draft_where_it_was_made(self):
        from saarthi import reveal
        with mock.patch("saarthi.reveal.sh", lambda cmd: (True, "")) as _:
            ok, msg = reveal.show({"kind": "file", "app": "Finder", "path": "~/Desktop/a.pdf"})
        self.assertTrue(ok)
        self.assertIn("Finder", msg)
        opened = []
        with mock.patch("saarthi.reveal.open_url", lambda u, b=None: (opened.append((u, b)) or True, "opened")):
            reveal.show(reveal.target_from_tool({"what": "url", "target": "https://mail.google.com/x",
                                                 "app": "Google Chrome"}))
        self.assertEqual(opened, [("https://mail.google.com/x", "Google Chrome")])
        scripts = []
        ok, _ = reveal.show({"kind": "note", "app": "Notes", "name": "Groceries"},
                            script_runner=lambda s: (scripts.append(s) or True, ""), can_script=lambda a: True)
        self.assertTrue(ok and 'show note "Groceries"' in scripts[0])
        with mock.patch("saarthi.reveal.open_app", lambda n: (True, f"opened {n}")):
            ok, msg = reveal.show({"kind": "note", "app": "Notes", "name": "Groceries"},
                                  script_runner=lambda s: self.fail("no script without permission"),
                                  can_script=lambda a: False)
        self.assertEqual(msg, "opened Notes")   # no Automation prompt mid-task: just the app

    def test_calendar_runs_are_never_saved_as_recipes(self):
        w = World()
        w.reply(call("calendar", 1, action="create", title="Meeting", start=TODAY_NOON, minutes=None, end=None,
                     day=None, query=None, id=None, calendar=None, intent="Add"), done(2))
        w.run("add a meeting today at 12")
        self.assertFalse((w.tmp / "runs" / "recipes.json").exists() and
                         "add a meeting" in (w.tmp / "runs" / "recipes.json").read_text())


# ---- scenario 3: which calendar, asked once and remembered ------------------------------------ #

class WhichCalendar(unittest.TestCase):
    def test_asked_once_then_remembered(self):
        w = World(calendar_fact=None)
        s = w.run("add a meeting to my calendar today at 12")
        self.assertEqual((s["route"], s["final_text"], s["model_calls"]),
                         ("conversation", "Apple Calendar or Google Calendar?", 0))
        self.assertEqual(w.client.requests, [])
        w.reply(call("calendar", 1, action="create", title="Meeting", start=TODAY_NOON, minutes=None, end=None,
                     day=None, query=None, id=None, calendar=None, intent="Add"), done(2))
        s = w.run("Apple")
        self.assertEqual(choices.calendar_preference(w.memory), "apple")
        sent = "\n".join(str(i.get("content")) for i in w.client.requests[0]["input"] if isinstance(i, dict))
        self.assertIn("(in Apple Calendar)", sent)
        self.assertIn("I use Apple Calendar", sent)               # the remembered fact goes to the planner
        self.assertEqual(s["resolved_task"], "add a meeting to my calendar today at 12 (in Apple Calendar)")
        w.reply(done(3, "Free all afternoon.", answer="- Nothing after 12"))
        s = w.run("what's on my calendar today?")
        self.assertEqual(s["route"], "planner")                    # never asked again

    def test_google_answer_and_named_calendars_skip_the_question(self):
        w = World(calendar_fact=None)
        w.run("add lunch to my calendar at 1")
        w.reply(done(1, "Added."))
        w.run("google calendar")
        self.assertEqual(choices.calendar_preference(w.memory), "google")
        w2 = World(calendar_fact=None)
        w2.reply(done(1, "Added."))
        self.assertEqual(w2.run("add it to my Google Calendar at 3")["route"], "planner")

    def test_answers(self):
        for t in ("apple", "Apple Calendar", "the calendar app", "icloud"):
            self.assertEqual(choices.calendar_answer(t), "apple", t)
        for t in ("google", "Google Calendar.", "gcal", "the google one"):
            self.assertEqual(choices.calendar_answer(t), "google", t)
        self.assertIsNone(choices.calendar_answer("add lunch"))


# ---- the question/action classification ---------------------------------------------------- #

class QuestionOrAction(unittest.TestCase):
    def test_polite_requests_are_actions(self):
        for t in ("Hey Sarthi, can you switch that meeting to three?",
                  "Hey Sarthi, in my calendar, can you please add a meeting for today at 12?",
                  "Can you please show me as well, like please open the calendar and then show it to me.",
                  "open safari?",
                  "Can you find the latest docx file for the project and make a draft email with it"):
            self.assertFalse(planner.asks_for_information(t), t)

    def test_questions_stay_questions(self):
        for t in ("can you tell me my unread emails?", "what is the weather?", "read my unread emails",
                  "how many tabs are open", "could you check if I have any meetings today?", "did he reply?",
                  "find my resume", "is my wifi on?"):
            self.assertTrue(planner.asks_for_information(t), t)

    def test_no_missing_answer_warning_for_an_action(self):
        io = IO()
        client = FakeClient([[call("key", 1, combo="cmd+s", intent="Save"), done(2, "Saved.")]])
        with mock.patch("saarthi.planner.time.sleep", lambda s: None), \
                mock.patch("saarthi.planner.fx.status", lambda *a, **k: None), \
                mock.patch("saarthi.tools.press_combo", lambda c: None):
            _, _, stats = planner.run_planner("Hey Sarthi, can you switch that meeting to three?", ARGS, Log(),
                                              io=io, client=client, ax=FakeAX())
        self.assertNotIn("no_answer", stats["warnings"])
        self.assertFalse(any(planner.NO_ANSWER_WARNING in line for line in io.lines))


# ---- Automation: -1743 and a prompt about to show --------------------------------------------- #

class AutomationRefused(unittest.TestCase):
    SCRIPT = 'tell application "Calendar" to get name of calendars'

    def test_denied_names_the_app_and_tells_the_model_to_change_route(self):
        w = World()
        w.script_result = (False, "execution error: Not authorized to send Apple events to Calendar. (-1743)")
        w.reply(call("run_applescript", 1, script=self.SCRIPT, intent="Read calendars"))
        w.reply(call("calendar", 2, action="find", title=None, start=None, minutes=None, end=None, day=None,
                     query=None, id=None, calendar=None, intent="Check calendar"), done(3, "Nothing today."))
        io = IO()
        s = w.run("list my calendars", io=io)
        second = w.client.requests[1]["input"]
        refusal = next(i["output"] for i in second if isinstance(i, dict) and i.get("type") == "function_call_output")
        self.assertIn("refused Saarthi permission to control Calendar", refusal)
        self.assertIn("Don't script Calendar again", refusal)
        self.assertEqual(io.permissions, [("Calendar", "denied")])
        self.assertEqual(s["permission"]["app"], "Calendar")
        self.assertIn("Privacy_Automation", s["permission"]["pane"])
        self.assertTrue(any("System Settings > Privacy & Security > Automation" in line for line in io.lines))

    def test_a_prompt_about_to_show_is_announced_first(self):
        w = World()
        w.automation = "ask"
        w.reply(call("run_applescript", 1, script=self.SCRIPT, intent="Read calendars"), done(2))
        io = IO()
        w.run("list my calendars", io=io)
        self.assertEqual(io.permissions, [("Calendar", "asking")])

    def test_denied_app_parsing(self):
        self.assertEqual(automation.denied_app('tell application "Google Chrome" to activate',
                                               "Google Chrome got an error: Not authorized to send Apple events "
                                               "to Google Chrome. (-1743)"), "Google Chrome")
        self.assertEqual(automation.denied_app('tell application "System Events" to keystroke "a"',
                                               "System Events got an error: osascript is not allowed to send "
                                               "keystrokes. (-1743)"), "System Events")
        self.assertIsNone(automation.denied_app("x", "syntax error"))
        self.assertEqual(automation.apps_in('tell application "Mail"\nend tell\ntell application "Mail" to x'), ["Mail"])

    def test_state_without_a_prompt(self):
        self.assertEqual(automation.state("Calendar", checker=lambda b: 0), "allowed")
        self.assertEqual(automation.state("Calendar", checker=lambda b: -1743), "denied")
        self.assertEqual(automation.state("Calendar", checker=lambda b: -1744), "ask")
        self.assertEqual(automation.state("Calendar", checker=lambda b: -600), "unknown")
        self.assertEqual(automation.state("Some Unknown App", checker=lambda b: 0), "unknown")

    def test_phone_gets_the_switch_offer_and_switch_reruns_in_screen_control(self):
        bus = EventBus()
        io = RemoteIO(bus, auto=True, echo=False)
        io.permission("Calendar", "asking")
        ev = [e for e in bus.since(0, 0) if e["type"] == "permission"][-1]
        self.assertEqual(ev["text"], "The Mac is asking for permission to control Calendar. Approve it on the "
                                     "Mac, or switch this task to Screen control?")
        runs = []
        first_started = threading.Event()

        def fake_run(task, args, io):
            runs.append((task, args.mode))
            if len(runs) == 1:
                first_started.set()
                while True:
                    io.checkpoint()
                    time.sleep(0.02)
            return {"outcome": "finished"}
        r = Runner(bus, lambda t, o: NS(mode=o.get("mode")), fake_run, lambda auto: RemoteIO(bus, auto, echo=False))
        r.start("add a meeting today at 12", {"via": "phone", "mode": "fast"})
        first_started.wait(2)
        self.assertIsNone(r.switch_mode("screen"))
        for _ in range(100):
            if len(runs) == 2 and not r.running:
                break
            time.sleep(0.03)
        self.assertEqual(runs, [("add a meeting today at 12", "fast"), ("add a meeting today at 12", "screen")])
        self.assertEqual(r.switch_mode("screen"), "No task is running.")


# ---- routing in all three modes, and the overrides ------------------------------------------ #

class Routing(unittest.TestCase):
    def test_fast_uses_the_planner(self):
        w = World()
        w.reply(done(1, "Done."))
        s = w.run("open the downloads folder in finder")
        self.assertEqual((s["route"], s["mode"], w.screen_runs), ("planner", "fast", []))
        self.assertNotIn("Show me mode", w.instructions())

    def test_show_me_works_through_the_ui_and_points_first(self):
        w = World()
        w.reply(call("calendar", 1, action="create", title="Meeting", start=TODAY_NOON, minutes=None, end=None,
                     day=None, query=None, id=None, calendar=None, intent="Add"),
                call("press", 2, id=1, intent="New event"), done(3))
        w.reply(call("press", 4, id=1, intent="New event"), done(5, "There it is."))
        s = w.run("add a meeting today at 12", mode="show")
        self.assertEqual(s["mode"], "show")
        self.assertIn("Show me mode", w.instructions(0))
        first = [i for i in w.client.requests[1]["input"] if isinstance(i, dict) and i.get("type") == "function_call_output"]
        self.assertIn("this is Show me mode", first[0]["output"])   # the background create was refused
        self.assertEqual(w.calendar.events, {})
        self.assertIn(("point_at", 1), w.executed)                   # the cursor went there before the press
        self.assertEqual(w.calendar.shown, [])                       # nothing to reveal: it happened on screen

    def test_show_me_allows_a_script_after_the_ui_failed(self):
        w = World()
        w.failing = {"press"}
        w.reply(call("press", 1, id=1, intent="New event"))
        w.reply(call("tell_user", 2, text="The window didn't respond, so I added it directly", kind="milestone"),
                call("calendar", 3, action="create", title="Meeting", start=TODAY_NOON, minutes=None, end=None,
                     day=None, query=None, id=None, calendar=None, intent="Add"), done(4))
        s = w.run("add a meeting today at 12", mode="show")
        self.assertEqual(s["outcome"], "finished")
        self.assertEqual(len(w.calendar.events), 1)

    def test_screen_control_goes_straight_to_the_screen_route(self):
        w = World()
        s = w.run("add a meeting today at 12", mode="screen")
        self.assertEqual(w.client.requests, [])                     # no planner call
        self.assertEqual([m for _, m in w.screen_runs], ["screen"])
        self.assertTrue(w.screen_runs[0][0].endswith("Task: add a meeting today at 12"))  # facts first, then the task
        self.assertEqual((s["route"], s["mode"], s["outcome"]), ("screen", "screen", "finished"))
        self.assertRegex(s["receipt"], r"^Screen control · 6 steps · \d+ s$")
        saved = json.loads(next((w.tmp / "runs").glob("*/summary.json")).read_text())
        self.assertEqual(saved["mode"], "screen")
        self.assertIn("Screen control · 6 steps", saved["receipt"])

    def test_screen_control_says_what_is_missing_and_never_falls_back(self):
        w = World()
        w.screen_ok = False
        s = w.run("add a meeting today at 12", mode="screen")
        self.assertEqual((s["outcome"], w.screen_runs, w.client.requests), ("error", [], []))
        self.assertIn("Screen Recording", s["final_text"])
        self.assertIn("Privacy_ScreenCapture", s["settings_pane"])
        w.screen_ok, w.ax_ok = True, False
        s = w.run("add a meeting today at 12", mode="screen")
        self.assertIn("Accessibility", s["final_text"])
        self.assertIn("Privacy_Accessibility", s["settings_pane"])
        self.assertEqual(w.screen_runs, [])

    def test_shortcut_rules_stay_instant_in_screen_control(self):
        w = World()
        s = w.run("volume 30", mode="screen")
        self.assertEqual((s["route"], s["model_calls"], s["mode"]), ("rules", 0, "screen"))
        self.assertEqual((w.screen_runs, w.client.requests), ([], []))

    def test_overrides_by_phrase(self):
        self.assertEqual(modes.resolve("add a meeting at 12, do it on screen", "fast"),
                         ("screen", "add a meeting at 12", "task"))
        self.assertEqual(modes.resolve("use the screen to add a meeting at 12", "fast")[0], "screen")
        self.assertEqual(modes.resolve("show me how to make a note called Groceries", "fast"),
                         ("show", "make a note called Groceries", "task"))
        self.assertEqual(modes.resolve("open notes quickly", "screen"), ("fast", "open notes", "task"))
        self.assertEqual(modes.resolve("add it in the background", "show"), ("fast", "add it", "task"))
        self.assertEqual(modes.resolve("make a note", "show"), ("show", "make a note", "setting"))
        self.assertEqual(modes.resolve("make a note", None), ("fast", "make a note", "setting"))

    def test_an_override_in_the_task_wins_over_the_setting(self):
        w = World()
        io = IO()
        s = w.run("add a meeting today at 12, do it on screen", io=io)
        self.assertTrue(w.screen_runs[0][0].endswith("Task: add a meeting today at 12"))   # the phrase is gone
        self.assertEqual((s["mode"], io.modes), ("screen", [("screen", "task")]))
        s = w.run("open notes quickly", mode="screen")
        self.assertEqual(s["mode"], "fast")


# ---- Part 5: Fast mode looks before it hands over ------------------------------------------- #

class LookBeforeHandover(unittest.TestCase):
    def test_use_screen_without_a_look_is_refused(self):
        client = FakeClient([[call("use_screen", 1, reason="can't find it", progress="")],
                             [done(2, "Found it.")]])
        with mock.patch("saarthi.planner.time.sleep", lambda s: None):
            outcome, _, stats = planner.run_planner("t", ARGS, Log(), io=IO(), client=client, ax=FakeAX())
        self.assertEqual(outcome, "finished")
        out = client.requests[1]["input"][-1]
        self.assertIn("use look first", out["output"])
        self.assertIn("handover_before_look", stats["warnings"])

    def test_running_out_of_steps_without_a_look_does_not_hand_over(self):
        from saarthi.cli import build_parser
        limit = build_parser().parse_args([]).max_steps
        w = World()
        for i in range(limit):
            w.reply(call("read_text", i, app=None, max_chars=None))
        s = w.run("check whether anup replied to my three emails and draft a reminder")
        self.assertEqual((s["route"], s["outcome"]), ("planner", "max_steps"))
        self.assertEqual(w.screen_runs, [])
        budget = [i for i in w.client.requests[limit - 3]["input"] if isinstance(i, dict) and i.get("role") == "user"]
        self.assertIn("3 model calls left", budget[-1]["content"])

    def test_after_a_look_running_out_still_hands_over(self):
        w = World()
        stuck = mock.patch("saarthi.planner.run_planner",
                           lambda *a, **k: ("max_steps", "stuck", dict(looks=1, model_calls=15, actions=20)))
        s = w.run("draw a cat in the canvas", more=[stuck])
        self.assertEqual(s["route"], "planner->screen")
        self.assertEqual(len(w.screen_runs), 1)


# ---- the phone's own mode, the one-time card, frames -------------------------------------- #

class PhoneModes(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bus = EventBus()
        self.started: list = []
        self.release = threading.Event()

        def fake_run(task, args, io):
            self.started.append((task, args))
            self.release.wait(2)
            return {"outcome": "finished"}
        self.runner = Runner(self.bus, srvmod.make_task_args, fake_run, lambda auto: RemoteIO(self.bus, auto, echo=False),
                             narrate=False)
        self.auth = Auth(self.tmp / "sessions.json")
        self.mac = ["fast"]
        self.app = srvmod.App(self.runner, self.bus, self.auth, self.tmp, set(), live_view=True, default_auto=False,
                              mac_mode=lambda: self.mac[0])
        self.srv = srvmod.make_server(self.app, "127.0.0.1", 0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.release.set()
        self.srv.shutdown()
        self.srv.server_close()

    def pair(self) -> str:
        token = self.auth.redeem(self.auth.new_pairing_code(), "phone", None)
        return token

    def req(self, method, path, token, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=5)
        headers = {"Cookie": f"mp_session={token}", "X-Saarthi": "1", "Content-Type": "application/json"}
        c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, (json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data)

    def test_page_loads_the_mode_chip_card_and_steps(self):
        status, page = self.req("GET", "/", "")
        self.assertEqual(status, 200)
        self.assertIn(b'src="/modes.js"', page)
        self.assertIn(b'href="/modes.css"', page)
        status, js = self.req("GET", "/modes.js", "")
        self.assertEqual(status, 200)
        for hook in (b"window.liveEvent", b"/api/mode", b"/api/switch", b'"frame"', b'"permission"'):
            self.assertIn(hook, js)
        self.assertNotIn(b"innerHTML", js)                                       # server text stays text
        self.assertEqual(self.req("GET", "/modes.css", "")[0], 200)

    def test_one_time_card_once_per_phone(self):
        a, b = self.pair(), self.pair()
        _, st = self.req("GET", "/api/state", a)
        self.assertEqual(st["mode_card"], modes.PHONE_CARD)
        self.assertIn("never stops for app permissions", st["mode_card"])
        self.assertEqual([m["id"] for m in st["modes"]], ["fast", "show", "screen"])
        self.assertTrue(all(m["why"] for m in st["modes"]))
        self.assertEqual((st["mode"], st["mode_chosen"]), ("fast", False))
        self.req("POST", "/api/mode", a, {"card": "seen"})                     # "Keep Fast"
        self.assertIsNone(self.req("GET", "/api/state", a)[1]["mode_card"])
        self.assertEqual(self.req("GET", "/api/state", b)[1]["mode_card"], modes.PHONE_CARD)  # the other phone
        self.req("POST", "/api/mode", b, {"mode": "screen"})                     # "Use Screen control"
        _, st = self.req("GET", "/api/state", b)
        self.assertEqual((st["mode"], st["mode_chosen"], st["mode_card"]), ("screen", True, None))
        self.mac[0] = "show"
        c = self.pair()
        self.assertIsNone(self.req("GET", "/api/state", c)[1]["mode_card"])    # only offered when the Mac is in Fast

    def test_the_phones_mode_applies_to_its_tasks_only(self):
        phone = self.pair()
        self.req("POST", "/api/mode", phone, {"mode": "screen"})
        status, _ = self.req("POST", "/api/task", phone, {"task": "add a meeting today at 12"})
        self.assertEqual(status, 200)
        for _ in range(50):
            if self.started:
                break
            time.sleep(0.02)
        self.assertEqual(self.started[0][1].mode, "screen")
        self.assertEqual(self.mac[0], "fast")                                 # the Mac's setting is unchanged
        self.release.set()
        self.runner._thread.join(2)
        # a task that says its own mode wins
        self.release.clear()
        self.req("POST", "/api/task", phone, {"task": "x", "mode": "show"})
        for _ in range(50):
            if len(self.started) == 2:
                break
            time.sleep(0.02)
        self.assertEqual(self.started[1][1].mode, "show")
        self.assertEqual(self.req("POST", "/api/mode", phone, {"mode": "warp"})[0], 400)

    def test_bridge_uses_the_macs_mode_for_its_own_tasks(self):
        from saarthi.bridge import Bridge, make_bridge_args
        got = []
        b = Bridge(NS(write=lambda s: None, flush=lambda: None), run_task=lambda t, a, io: got.append(a.mode) or {},
                   runs_dir=self.tmp, permissions_fn=lambda: {})
        b.handle({"cmd": "mode", "mode": "show"})
        b.handle({"cmd": "run", "task": "make a note"})
        b.runner._thread.join(2)
        self.assertEqual(got, ["show"])
        self.assertEqual(make_bridge_args("t", {"mode": "screen"}).mode, "screen")
        self.assertEqual(make_bridge_args("t", {}).mode, "fast")
        b.close()

    def test_annotated_frames_reach_the_phone(self):
        io = RemoteIO(self.bus, auto=True, echo=False)
        log = RunLog(self.tmp / "runs", "t", "m")
        log.on_frame = io.frame
        import base64
        import io as _io
        buf = _io.BytesIO()
        Image.new("RGB", (200, 120), "white").save(buf, format="JPEG")
        shot = base64.b64encode(buf.getvalue()).decode()
        log.screenshot(shot)
        log.mark("click", {"coordinate": [50, 60]})
        log.screenshot(shot)          # the first frame is finished: it goes out with its click drawn on it
        log.finish({"outcome": "finished"})
        frames = [e for e in self.bus.since(0, 0) if e["type"] == "frame"]
        self.assertEqual([(f["n"], f["caption"]) for f in frames], [(1, "click"), (2, "looked")])
        status, data = self.req("GET", frames[0]["url"], self.pair())
        self.assertEqual(status, 200)
        img = Image.open(_io.BytesIO(data)).convert("RGB")
        r, g, b = img.getpixel((50 + 9, 60))     # on the red ring drawn around the click
        self.assertGreater(r, 150)
        self.assertLess(g, 120)
        self.assertEqual(self.req("GET", "/api/frame/nope.jpg", self.pair())[0], 404)

    def test_switch_endpoint(self):
        phone = self.pair()
        self.assertEqual(self.req("POST", "/api/switch", phone, {"mode": "screen"})[0], 409)   # nothing running


class CalendarTool(unittest.TestCase):
    def test_create_find_move_delete_with_ids(self):
        cal = FakeCalendar()
        ok, out, e = calendar_kit.run({"action": "create", "title": "Standup", "start": TODAY_NOON}, cal)
        self.assertTrue(ok)
        self.assertIn("(id EV1)", out)
        ok, out, _ = calendar_kit.run({"action": "find", "query": "standup", "day": "today"}, cal)
        self.assertIn("'Standup'", out)
        ok, out, e = calendar_kit.run({"action": "move", "id": "EV1", "start": TODAY_THREE}, cal)
        self.assertTrue(out.startswith("Moved to 'Standup'") and e["end"].endswith("16:00"))
        self.assertEqual(calendar_kit.run({"action": "move", "start": TODAY_THREE}, cal)[0], False)
        ok, out, _ = calendar_kit.run({"action": "delete", "id": "EV1"}, cal)
        self.assertEqual(cal.events, {})

    def test_bad_times_and_no_access(self):
        with self.assertRaises(ValueError):
            calendar_kit.parse_time("noon")
        ok, out, _ = calendar_kit.run({"action": "find"}, FakeCalendar(access="denied"))
        self.assertFalse(ok)
        self.assertIn("Privacy & Security > Calendars", out)

    def test_delete_always_asks(self):
        from saarthi.safety import risk_reason
        self.assertEqual(risk_reason("calendar", {"action": "delete", "id": "EV1"}), "deletes a calendar event")
        self.assertEqual(risk_reason("calendar", {"action": "create"}), "")

    def test_show_script_builds_dates_without_parsing_strings(self):
        s = calendar_kit.show_script({"start": "2026-01-31T12:00", "uid": "U1", "calendar": "Work"}, None)
        self.assertIn("set day of d to 1", s.split("set month")[0])   # day 1 first: no month overflow
        self.assertIn('show (first event of calendar "Work" whose uid is "U1")', s)
        self.assertNotIn('date "', s)

    def test_result_line(self):
        now = datetime(2026, 12, 17, 9, 58)
        e = {"start": "2026-12-17T12:00"}
        self.assertEqual(calendar_kit.result_line("create", e, now), "Added — 12:00 today.")
        self.assertEqual(calendar_kit.result_line("move", {"start": "2026-12-18T15:00"}, now), "Moved — 15:00 tomorrow.")


if __name__ == "__main__":
    unittest.main()


class FastModePointer(unittest.TestCase):
    """Fast mode glides the pointer onto what it presses, with no model call, only when that
    element's app is in front."""

    class AX:
        cache_app = "Mail"
        front = "Mail"
        def frontmost(self): return self.front
        def rect(self, i): return (100, 200, 40, 20)

    def test_glides_onto_the_element_in_the_front_app(self):
        with mock.patch.object(planner.fx, "glide") as glide, mock.patch.object(planner.fx, "ENABLED", True), \
                mock.patch.dict("os.environ", {"SAARTHI_POINTER": "1"}):
            planner._glide_to(self.AX(), 3)
        glide.assert_called_once_with(120, 210)

    def test_never_points_into_an_app_behind(self):
        ax = self.AX()
        ax.front = "Safari"
        with mock.patch.object(planner.fx, "glide") as glide, mock.patch.object(planner.fx, "ENABLED", True):
            planner._glide_to(ax, 3)
        glide.assert_not_called()

    def test_can_be_turned_off(self):
        with mock.patch.object(planner.fx, "glide") as glide, mock.patch.object(planner.fx, "ENABLED", True), \
                mock.patch.dict("os.environ", {"SAARTHI_POINTER": "0"}):
            planner._glide_to(self.AX(), 3)
        glide.assert_not_called()


class HandoverNote(unittest.TestCase):
    """Running out of planner calls mid-task: the screen route carries on, with what was done and read."""

    def test_says_what_was_done_and_read(self):
        stats = {"done": ["Opening producthunt.com", "Filling in 'Name'", "Filling in 'Name'"],
                 "read": ["TAGLINE:\nSay it. Saarthi does it."]}
        note = planner.handover_note(stats, "")
        self.assertIn("Already done, don't redo: Opening producthunt.com; Filling in 'Name'.", note)
        self.assertIn("Say it. Saarthi does it.", note)
        self.assertIn("continue from there", note)

    def test_nothing_done_gives_no_note(self):
        self.assertEqual(planner.handover_note({}, ""), "")

    def test_reads_are_capped(self):
        note = planner.handover_note({"read": ["x" * 3000, "y" * 3000]}, "")
        self.assertLess(len(note), planner.HANDOVER_READ_CHARS + 200)
