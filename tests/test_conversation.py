"""Short-term conversation and long-term memory (saarthi/conversation.py, saarthi/memory.py).

The acceptance scenarios, end to end through pipeline.run_task with a scripted fake model (no
OpenAI calls, nothing touches the Mac):
1 "how do I exit full screen?" then "can you do it for me?" exits full screen
2 "read my first 3 unread emails" then "reply to the second one ..." reaches the right email
3 "volume to 40", "a little more" (50), "again" (60), "undo": no model call; brightness too
4 "search for Magnus Carlsen" then "open his Wikipedia page": "his" resolved by the planner
5 a follow-up offer, then "yes" runs it (typed, or spoken after the offer's 30 s)
6 the phone, then the Mac ten minutes later, then live voice: one conversation
7 an hour later, or after "new conversation" / "forget that": the old context is gone
8 "delete them" still asks for approval
Plus the referential regex, expiry and clearing, and remembered facts.
"""
import json
import os
import re
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from fakes import FakeAX, FakeClient, SilentIO, call

from saarthi import conversation as convmod
from saarthi import live, memory, voice
from saarthi.cli import build_parser
from saarthi.conversation import Conversation, Turn, adjustment, is_new_conversation, is_yes, referential
from saarthi.memory import SECRET_REFUSAL, Memory
from saarthi.narrator import pick_followup
from saarthi.remote.session import EventBus, RemoteIO, Runner

EMAILS = ("- **Amagi**: Postal ballot notice. Vote by Friday.\n"
          "- **Priya Shah**: Dinner on Friday. Asks if you can come.\n"
          "- **Amazon**: Your order has shipped. Arrives Monday.")


class FakeVolume:
    """osascript for the volume and brightness rules: keeps a level, records the scripts."""

    def __init__(self, level=30):
        self.level, self.scripts = level, []

    def __call__(self, script, timeout=30):
        self.scripts.append(script)
        m = re.search(r"set volume output volume \((.+?)\)\n", script)
        if m:
            prev = self.level
            self.level = max(0, min(100, eval(m[1].replace("p", str(prev)))))  # "40" or "p + (10)"
            return True, f"{prev},{self.level}"
        return True, ""

    def brightness_presses(self):
        return [s.count("key code 144") - s.count("key code 145") for s in self.scripts if "key code" in s]


class World:
    """One engine: a conversation, a memory, a fake model, fake tools. run() is one task."""

    def __init__(self, replies=(), facts_dir=None):
        self.tmp = Path(tempfile.mkdtemp())
        self.now = [1_000_000.0]
        self.conv = Conversation(clock=lambda: self.now[0])
        self.memory = Memory((facts_dir or self.tmp / "config") / "memory.json")
        self.client = FakeClient(list(replies))
        self.executed: list = []
        self.volume = FakeVolume()
        self.opened: list = []

    def reply(self, *calls):
        self.client.replies.append(list(calls))

    def args(self, task, via="typed"):
        a = build_parser().parse_args([task, "--no-screen", "--auto", "--runs-dir", str(self.tmp / "runs")])
        a.conversation, a.memory, a.via = self.conv, self.memory, via
        return a

    def patches(self):
        from saarthi import planner
        real = planner.run_planner

        def run_planner(task, args, log, io=None, ax=None, context=""):
            return real(task, args, log, io=io, client=self.client, ax=ax, looker=NS(last=None), context=context)

        def execute_tool(name, a, ax):
            self.executed.append((name, a))
            return True, f"ran {name}"
        return [mock.patch("saarthi.pipeline.screen_locked", lambda: False),
                mock.patch("saarthi.keyboard.require_accessibility", lambda: None),
                mock.patch("saarthi.accessibility.AX", FakeAX),
                mock.patch("saarthi.planner.run_planner", run_planner),
                mock.patch("saarthi.planner.execute_tool", execute_tool),
                mock.patch("saarthi.planner.time.sleep", lambda s: None),
                mock.patch("saarthi.rules.osascript", self.volume),
                mock.patch("saarthi.rules.open_url", lambda u, b=None: (self.opened.append(u) or True, f"opened {u}"))]

    def run(self, task, via="typed", io=None):
        from saarthi.pipeline import run_task
        io = io or SilentIO()
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            return run_task(task, self.args(task, via), io)
        finally:
            for p in reversed(ps):
                p.stop()

    def request(self, n=-1) -> str:
        """The text the model got in request n (all user messages joined)."""
        return "\n".join(str(i.get("content")) for i in self.client.requests[n]["input"]
                         if isinstance(i, dict) and i.get("role") == "user")

    def calls(self) -> int:
        return len(self.client.requests)


def done(i, summary="Done.", answer=None, followup=None, followup_task=None, resolved_task=None):
    return call("done", i, summary=summary, answer=answer, followup=followup, followup_task=followup_task,
                resolved_task=resolved_task)


class Scenarios(unittest.TestCase):
    def test_1_do_it_for_me_exits_full_screen(self):
        w = World()
        w.reply(done(1, "Here's how.", answer="Press **Control–Command–F** to exit full screen."))
        first = w.run("Hey, how can I disable the full screen?")
        self.assertNotIn("Conversation so far", w.request(0))   # nothing before: nothing sent
        w.reply(call("key", 2, combo="ctrl+cmd+f", intent="Exit full screen"),
                done(3, "You're out of full screen.", resolved_task="exit full screen"))
        s = w.run("Can you do it for me?")
        sent = w.request(1)
        self.assertIn("Conversation so far", sent)
        self.assertIn("Control–Command–F", sent)
        self.assertLess(sent.index("Conversation so far"), sent.index("Can you do it for me?"))  # before the task
        self.assertIn(("key", {"combo": "ctrl+cmd+f", "intent": "Exit full screen"}), w.executed)
        self.assertEqual((s["outcome"], s["resolved_task"]), ("finished", "exit full screen"))
        self.assertEqual(w.calls(), 2)                           # no extra model call anywhere
        run_dir = next(d for d in (w.tmp / "runs").iterdir() if d.is_dir() and "Can you" in (d / "task.txt").read_text())
        self.assertEqual(json.loads((run_dir / "summary.json").read_text())["resolved_task"], "exit full screen")
        self.assertFalse((w.tmp / "runs" / "recipes.json").exists())  # "do it" must never become a recipe
        self.assertGreater(s["context_tokens"], 0)
        self.assertEqual(first["route"], "planner")
        self.assertEqual([t.resolved for t in w.conv.turns()], ["", "exit full screen"])

    def test_1b_still_unclear_asks_one_question_with_the_likely_meaning(self):
        w = World()
        w.reply(done(1, answer="Press **Control–Command–F**."))
        w.run("how do I exit full screen?")
        w.reply(done(2, "Asked which window.", followup="Exit full screen in Chrome?",
                     followup_task="Exit full screen in Google Chrome"))
        s = w.run("do it")
        self.assertTrue(s["clarify"])
        f = pick_followup(s, "off", busy=True)                   # shown whatever the setting: it is the result
        self.assertEqual(f, {"text": "Exit full screen in Chrome?", "task": "Exit full screen in Google Chrome",
                             "offer": True})
        w.reply(call("key", 3, combo="ctrl+cmd+f", intent=None), done(4))
        s = w.run("yes")
        self.assertIn("Exit full screen in Google Chrome", w.request(-1))
        self.assertEqual(s["resolved_task"], "Exit full screen in Google Chrome")

    def test_2_reply_to_the_second_one(self):
        w = World()
        w.reply(call("read_text", 1, app="Google Chrome", max_chars=None),
                done(2, "You've got three new ones.", answer=EMAILS))
        w.run("read my first 3 unread emails")
        w.reply(call("press", 3, id=1, intent="Reply"), call("type_text", 4, text="I'll call tomorrow."),
                done(5, "Your reply's drafted.", resolved_task="reply to Priya Shah's 'Dinner on Friday' email: "
                                                                 "I'll call tomorrow"))
        s = w.run("reply to the second one saying I'll call tomorrow")
        sent = w.request(-1)
        self.assertIn("Priya Shah", sent)
        self.assertIn("Dinner on Friday", sent)
        self.assertIn("Priya Shah", s["resolved_task"])
        self.assertIn(("type_text", {"text": "I'll call tomorrow."}), w.executed)
        # what the task touched is kept in memory for the next follow-up, never in the run log
        self.assertIn("pressed 'Compose' in Mail", w.conv.last().facts)
        for d in (w.tmp / "runs").iterdir():
            if d.is_dir():
                self.assertNotIn("pressed 'Compose'", (d / "summary.json").read_text())
                self.assertNotIn("memo", json.loads((d / "summary.json").read_text()))

    def test_3_volume_a_little_more_again_undo_with_no_model(self):
        w = World()
        w.volume.level = 25
        s = w.run("volume to 40")
        self.assertEqual((s["route"], w.volume.level, s["say"]), ("rules", 40, s["say"]))
        s = w.run("a little more")
        self.assertEqual((s["route"], w.volume.level, s["model_calls"]), ("rules", 50, 0))
        self.assertIn("50", s["say"])
        self.assertEqual(s["resolved_task"], "volume up 10")
        s = w.run("again")
        self.assertEqual(w.volume.level, 60)
        self.assertLess(s["wall_secs"], 1)
        w.run("undo")
        self.assertEqual(w.volume.level, 50)
        w.run("a bit less")
        self.assertEqual(w.volume.level, 40)
        self.assertEqual(w.calls(), 0)                         # instant: the model was never asked

    def test_3b_brightness(self):
        w = World()
        w.run("brightness up")
        w.run("a little more")
        w.run("again")
        w.run("undo")
        w.run("dimmer")
        self.assertEqual(w.volume.brightness_presses(), [2, 2, 2, -2, -2])
        self.assertEqual(w.calls(), 0)

    def test_3c_more_after_a_planner_task_goes_to_the_planner(self):
        w = World()
        w.reply(done(1, "Zoomed in."))
        w.run("zoom in on this page")
        w.reply(done(2, "More zoom."))
        s = w.run("a little more")
        self.assertEqual(s["route"], "planner")
        self.assertIn("zoom in on this page", w.request(-1))

    def test_4_his_wikipedia_page(self):
        w = World()
        s = w.run("search for Magnus Carlsen")
        self.assertEqual(s["route"], "rules")
        w.reply(call("open_url", 1, url="https://en.wikipedia.org/wiki/Magnus_Carlsen", browser=None),
                done(2, "Here's his Wikipedia page.", resolved_task="open Magnus Carlsen's Wikipedia page"))
        s = w.run("open his Wikipedia page")
        self.assertEqual(s["route"], "planner")             # not the "open <app>" rule
        self.assertIn("Magnus Carlsen", w.request(-1))
        self.assertEqual(s["resolved_task"], "open Magnus Carlsen's Wikipedia page")
        self.assertIn("opened https://en.wikipedia.org/wiki/Magnus_Carlsen", w.conv.last().facts)

    def test_5_yes_runs_the_offer(self):
        w = World()
        w.reply(call("open_url", 1, url="https://www.google.com/search?q=Magnus+Carlsen", browser=None),
                done(2, "Here's Magnus Carlsen.", followup="Want me to open his latest game?",
                     followup_task="Open Magnus Carlsen's latest game on chess.com"))
        w.run("find Magnus Carlsen's profile")
        w.reply(call("open_url", 3, url="https://www.chess.com/member/magnuscarlsen", browser=None), done(4))
        s = w.run("sure, go ahead")
        self.assertIn("Open Magnus Carlsen's latest game on chess.com", w.request(-1))
        self.assertEqual(s["resolved_task"], "Open Magnus Carlsen's latest game on chess.com")
        self.assertEqual(w.conv.last().offer_task, "")       # a second "yes" offers nothing

    def test_5b_a_spoken_yes_after_the_offer_window_still_works(self):
        bus = EventBus()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, io: {}, lambda auto: RemoteIO(bus, auto, echo=False),
                   narrate=False)
        r.conversation.add(Turn(said="find magnus", followup="Want me to open his latest game?",
                                offer_task="Open Magnus Carlsen's latest game on chess.com"))
        r.offer = None                                         # the 30 s window is over
        res = voice.handle_utterance(r, "yes")
        self.assertEqual((res["action"], res["text"]), ("task", "Open Magnus Carlsen's latest game on chess.com"))
        self.assertEqual(voice.handle_utterance(r, "yes")["action"], "ignored")
        r.conversation.add(Turn(said="x", followup="Want me to open it?", offer_task="Open it"))
        self.assertEqual(voice.handle_utterance(r, "no")["action"], "ignored")
        self.assertEqual(voice.handle_utterance(r, "yes")["action"], "ignored")  # "no" answered it

    def test_7_an_hour_later_the_context_is_gone(self):
        w = World()
        w.reply(done(1, answer="Press **Control–Command–F**."))
        w.run("how do I exit full screen?")
        w.now[0] += 31 * 60
        w.reply(done(2, "Asked.", answer="What would you like me to do?"))
        w.run("do it")
        self.assertNotIn("Conversation so far", w.request(-1))
        self.assertNotIn("Control–Command–F", w.request(-1))

    def test_7b_new_conversation_and_forget_that_clear_it(self):
        for words in ("new conversation", "forget that", "Start over.", "hey saarthi, start a new conversation"):
            w = World()
            w.reply(done(1, answer="Press **Control–Command–F**."))
            w.run("how do I exit full screen?")
            s = w.run(words)
            self.assertEqual((s["route"], s["model_calls"]), ("conversation", 0), words)
            self.assertEqual(w.conv.turns(), [])
            w.reply(done(2))
            w.run("do it")
            self.assertNotIn("Conversation so far", w.request(-1), words)

    def test_8_a_risky_follow_up_still_asks(self):
        w = World()
        w.reply(call("find_files", 1, query="invoice"),
                done(2, "Found two.", answer="- ~/Downloads/invoice-1.pdf\n- ~/Downloads/invoice-2.pdf"))
        w.run("find my invoice pdfs")
        w.reply(call("run_shell", 3, command="rm ~/Downloads/invoice-1.pdf ~/Downloads/invoice-2.pdf",
                     intent="Delete the two invoices"), done(4))
        io = SilentIO()                                        # says no to anything risky
        s = w.run("delete them", io=io)
        self.assertEqual(len(io.asked), 1)                     # asked, even with --auto
        self.assertNotIn("run_shell", [n for n, _ in w.executed])
        self.assertEqual(s["outcome"], "rejected")


class SharedAcrossDevices(unittest.TestCase):
    """Scenario 6: one conversation for the phone, the Mac and live voice."""

    def test_phone_then_mac_then_live(self):
        from saarthi.pipeline import run_task
        from saarthi.remote import server as srvmod
        from saarthi.remote.auth import Auth
        w = World()
        bus = EventBus()
        runner = Runner(bus, lambda t, o: w.args(t, o.get("via") or "typed"), run_task,
                        lambda auto: RemoteIO(bus, True, echo=False), conversation=w.conv, memory=w.memory,
                        narrate=False)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        auth = Auth(Path(tmp.name) / "sessions.json")
        app = srvmod.App(runner, bus, auth, Path(tmp.name), set(), False, False)
        app.live._watch = False
        srv = srvmod.make_server(app, "127.0.0.1", 0)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        import http.client as hc

        def http(method, path, body=None, cookie=""):
            c = hc.HTTPConnection("127.0.0.1", port, timeout=5)
            h = {"X-Saarthi": "1", "Origin": f"http://127.0.0.1:{port}", "Host": f"127.0.0.1:{port}",
                 "Cookie": cookie, "Content-Type": "application/json"}
            c.request(method, path, json.dumps(body) if body is not None else None, headers=h)
            r = c.getresponse()
            out = r.status, r.getheader("Set-Cookie"), r.read()
            c.close()
            return out
        _, set_cookie, _ = http("GET", f"/pair?code={auth.new_pairing_code()}")
        cookie = set_cookie.split(";")[0]

        def wait_idle():  # (time.sleep is patched out below: join the task's thread)
            for _ in range(100):
                t = runner._thread
                if t is not None:
                    t.join(5)
                    if not t.is_alive():
                        return
                threading.Event().wait(0.02)
            self.fail("task didn't end")

        ps = w.patches()
        for p in ps:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(ps)])
        # the phone: draft a note
        open_notes = NS(type="function_call", name="open_app", call_id="c1", arguments=json.dumps({"name": "Notes"}))
        w.reply(open_notes, call("type_text", 2, text="Quarterly numbers look good."),
                done(3, "Your note's ready."))
        status, _, _ = http("POST", "/api/task", {"task": "write a note saying quarterly numbers look good"}, cookie)
        self.assertEqual(status, 200)
        wait_idle()
        # the Mac, ten minutes later
        w.now[0] += 10 * 60
        w.reply(done(4, "Sent to Rahul.", resolved_task="send the 'Quarterly numbers look good' note to Rahul"))
        self.assertIsNone(runner.start("and send it to Rahul", {"via": "typed"}))
        wait_idle()
        sent = w.request(-1)
        self.assertIn("quarterly numbers look good", sent)
        self.assertIn("app Notes", sent)
        # the phone's state shows the thread, with what it meant
        _, _, body = http("GET", "/api/state", cookie=cookie)
        turns = json.loads(body)["conversation"]
        self.assertEqual([t["via"] for t in turns], ["phone", "typed"])
        self.assertEqual(turns[-1]["resolved"], "send the 'Quarterly numbers look good' note to Rahul")
        self.assertNotIn("facts", turns[-1])
        # live voice: a reference goes through, and the engine resolves it with the same conversation
        w.reply(done(5, "Done."))
        res = live.run_task(runner, "do that again", {"via": "live"})
        self.assertTrue(res["ok"])
        wait_idle()
        self.assertIn("send it to Rahul", w.request(-1))
        self.assertIn("Before this call", app.live.session("phone")["instructions"])
        # the phone's New conversation button clears it everywhere
        http("POST", "/api/conversation", {"clear": True}, cookie)
        self.assertEqual(w.conv.turns(), [])
        cleared = [e for e in bus.since(0, 0) if e["type"] == "conversation" and e["reason"] == "phone"]
        self.assertTrue(cleared)
        self.assertIn("cleared", live.note_for(cleared[-1])["text"])


class Store(unittest.TestCase):
    def test_keeps_the_last_six_and_trims_answers(self):
        c = Conversation()
        for i in range(9):
            c.add(Turn(said=f"t{i}"))
        self.assertEqual([t.said for t in c.turns()], [f"t{i}" for i in range(3, 9)])
        t = convmod.turn_from_summary("read it", {"answer": "x" * 5000, "outcome": "finished"})
        self.assertLessEqual(len(t.answer), convmod.ANSWER_CHARS)

    def test_expires_after_thirty_idle_minutes(self):
        now = [0.0]
        c = Conversation(clock=lambda: now[0])
        c.add(Turn(said="a"))
        now[0] += 29 * 60
        self.assertEqual(len(c.turns()), 1)
        c.add(Turn(said="b"))                    # a new task resets the idle clock
        now[0] += 29 * 60
        self.assertEqual(len(c.turns()), 2)
        now[0] += 2 * 60
        self.assertEqual(c.turns(), [])

    def test_the_block_stays_under_its_size(self):
        c = Conversation()
        for i in range(6):
            c.add(convmod.turn_from_summary(f"task {i}", {"answer": "y" * 2000, "final_text": "ok"}))
        b = c.block()
        self.assertLessEqual(len(b), convmod.BLOCK_CHARS)
        self.assertIn("task 5", b)                # the newest is never the one dropped
        self.assertLessEqual(convmod.tokens(b), 1500)

    def test_a_change_reaches_the_bus(self):
        bus = EventBus()
        r = Runner(bus, lambda t, o: NS(), lambda t, a, io: {}, lambda auto: RemoteIO(bus, auto, echo=False),
                   narrate=False)
        r.conversation.add(Turn(said="a"))
        r.clear_conversation()
        reasons = [e["reason"] for e in bus.since(0, 0) if e["type"] == "conversation"]
        self.assertEqual(reasons, ["turn", "button"])


class Referential(unittest.TestCase):
    def test_matches(self):
        for t in ["do it", "can you do it for me?", "Do that", "reply to it", "reply to the second one saying hi",
                  "open his Wikipedia page", "send it to Rahul", "and send it to Rahul", "delete them",
                  "the first one", "again", "a little more", "a bit less", "undo", "undo that", "yes", "sure",
                  "yes please", "go ahead", "read that email", "what did her email say", "forward those files",
                  "usko reply karo", "phir se", "turn it up", "open it", "close that"]:
            self.assertTrue(referential(t), t)

    def test_non_matches(self):
        for t in ["do the dishes list in Notes", "what time is it in Tokyo", "open Notes and make it bigger",
                  "volume to 40", "open Safari", "search for Magnus Carlsen", "read my unread emails",
                  "search for this week's weather", "turn on dark mode", "how do I exit full screen?",
                  "is it going to rain today in Delhi", "what is it like in Goa in December",
                  "remember that Rahul is rahul@example.com"]:
            self.assertFalse(referential(t), t)

    def test_kinds(self):
        self.assertEqual([adjustment(t) for t in ["again", "one more time", "a little more", "louder", "a bit less",
                                                  "turn it down", "undo", "put it back", "volume up"]],
                         ["again", "again", "more", "more", "less", "less", "undo", "undo", None])
        self.assertTrue(is_yes("Yes, go ahead."))
        self.assertFalse(is_yes("yes I want the blue one"))
        self.assertTrue(is_new_conversation("forget that"))
        self.assertFalse(is_new_conversation("forget that Rahul is my manager"))


class LongTermMemory(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.m = Memory(self.dir / "memory.json")

    def say(self, text):
        return memory.handle(text, self.m)

    def test_add_list_forget(self):
        self.assertEqual(self.say("remember that Rahul is rahul@example.com")["say"], "Got it, I'll remember that.")
        self.say("Saarthi, remember I use the Primary inbox")
        self.say("remember my manager is Priya")
        s = self.say("what do you remember?")
        self.assertEqual(s["answer"], "- Rahul is rahul@example.com\n- I use the Primary inbox\n- my manager is Priya")
        self.assertEqual(s["route"], "memory")
        self.assertIn("Rahul", self.say("forget that Rahul's email")["final_text"])
        self.assertEqual([f["text"] for f in self.m.facts()], ["I use the Primary inbox", "my manager is Priya"])
        self.assertIn("anything like that", self.say("forget about my dentist")["final_text"])
        self.assertEqual(Memory(self.dir / "memory.json").facts(), self.m.facts())   # it was saved

    def test_secrets_are_refused(self):
        for t in ["remember my Gmail password is hunter2", "remember the wifi passcode is 1234",
                  "remember my card number is 4111 1111 1111 1111", "remember 4111-1111-1111-1111 for Amazon",
                  "remember the OTP is 482913", "remember my verification code 482913",
                  "remember my API key sk-abcdefghijklmnopqrstuvwxyz123456", "remember my bank PIN is 4321"]:
            s = self.say(t)
            self.assertEqual(s["say"], SECRET_REFUSAL, t)
        self.assertEqual(self.m.facts(), [])
        self.say("remember Rahul's number is +91 98765 43210")   # a phone number is fine
        self.assertEqual(len(self.m.facts()), 1)

    def test_file_is_private(self):
        self.say("remember I use the Primary inbox")
        mode = stat.S_IMODE(os.stat(self.dir / "memory.json").st_mode)
        self.assertEqual(mode, 0o600)

    def test_not_a_fact(self):
        self.assertIsNone(memory.parse("remember to call mom at 5"))
        self.assertIsNone(memory.parse("open Notes"))
        self.assertEqual(memory.parse("forget that"), ("forget", "that"))  # the pipeline clears the conversation first

    def test_relevant_facts_reach_the_planner(self):
        w = World(facts_dir=self.dir)
        w.memory = self.m
        self.say("remember that Rahul is rahul@example.com")
        w.reply(done(1, "Drafted."))
        w.run("email Rahul the report")
        sent = w.request(-1)
        self.assertIn("Things the person asked you to remember", sent)
        self.assertIn("rahul@example.com", sent)

    def test_with_many_facts_only_matching_ones_go(self):
        for i in range(40):
            self.m.add(f"fact number {i} about topic{i}")
        self.m.add("Rahul is rahul@example.com")
        self.assertEqual(self.m.relevant("email Rahul the deck"), ["Rahul is rahul@example.com"])

    def test_never_saves_on_its_own(self):
        w = World(facts_dir=self.dir)
        w.reply(call("read_text", 1, app="Mail", max_chars=None),
                done(2, "Read it.", answer="Rahul's address is rahul@example.com"))
        w.run("what is Rahul's email address?")
        w.reply(done(3, "Okay."))
        w.run("my manager is Priya")
        self.assertFalse((self.dir / "memory.json").exists())

    def test_settings_commands(self):
        from saarthi.bridge import memory_command
        r = memory_command(self.m, {"op": "add", "text": "I prefer Chrome"})
        self.assertTrue(r["result"]["ok"])
        fid = r["facts"][0]["id"]
        self.assertFalse(memory_command(self.m, {"op": "add", "text": "my password is x"})["result"]["ok"])
        self.assertTrue(memory_command(self.m, {"op": "edit", "id": fid, "text": "I prefer Safari"})["result"]["ok"])
        self.assertEqual(memory_command(self.m, {"op": "list"})["facts"][0]["text"], "I prefer Safari")
        self.assertTrue(memory_command(self.m, {"op": "remove", "id": fid})["result"]["ok"])
        self.assertEqual(self.m.facts(), [])


class TokenOverhead(unittest.TestCase):
    def test_typical_and_worst_case(self):
        """Scenario-sized conversations: the note the planner gets, in tokens (printed with -v)."""
        c = Conversation()
        c.add(convmod.turn_from_summary("how do I exit full screen?", {
            "route": "planner", "outcome": "finished", "final_text": "Explained how to exit full screen.",
            "answer": "Press **Control–Command–F** to exit full screen. You can also move the pointer to the top "
                      "of the screen and click the green window button."}))
        one = convmod.tokens(c.block())
        c.add(convmod.turn_from_summary("read my first 3 unread emails", {
            "route": "planner", "outcome": "finished", "final_text": "You've got three new ones.", "answer": EMAILS},
            {"facts": ["opened https://mail.google.com/mail/u/0/#search/is%3Aunread"]}))
        two = convmod.tokens(c.block())
        full = Conversation()
        for i in range(6):
            full.add(convmod.turn_from_summary(f"task {i} " + "w" * 200, {"answer": "z" * 2000, "final_text": "f" * 300,
                                                                          "followup": "Want me to?" + "q" * 100}))
        worst = convmod.tokens(full.block())
        self.assertLess(one, 150)
        self.assertLess(two, 300)
        self.assertLessEqual(worst, 1500)
        if os.environ.get("SHOW_TOKENS"):
            print(f"\nconversation note: 1 turn {one} tokens, 2 turns {two}, worst case {worst}")


if __name__ == "__main__":
    unittest.main()
