"""Live voice (saarthi/live.py): the tool mapping on the Mac (bridge) and the phone (server),
risky approvals refused by voice, follow-ups resolved by the engine's conversation, one live call at a
time, the notes the engine feeds the voice model, cost and the daily cap. Fake tasks and a fake
key minter; nothing calls OpenAI or touches the Mac."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from saarthi import live
from saarthi.remote import server as srvmod
from saarthi.remote.auth import Auth
from saarthi.remote.session import EventBus, RemoteIO, Runner
from saarthi.voice import VOICE_REFUSED
from tests.test_bridge import start as start_bridge


def blocking_task(release: threading.Event, risk: str | None = None, answers: list | None = None):
    """A fake task that waits for `release` (or Stop); with `risk`, it first asks an approval."""
    def run(task, args, io):
        if risk is not None:
            answers.append(io.confirm(f"step of {task}", risk, intent=f"Send the email for {task}?"))
        while not release.is_set():
            io.checkpoint()
            time.sleep(0.02)
        return {"outcome": "finished", "final_text": f"Did {task}.", "answer": ""}
    return run


GOOD = "In Mail, reply to the email from Priya Shah with subject 'Dinner on Friday', saying: I'll be there."


class FollowUpTests(unittest.TestCase):
    """The engine keeps the conversation (conversation.py), so a follow-up may lean on it: the
    voice model passes it on and the engine resolves it, instead of a refusal."""

    def test_follow_ups_that_lean_on_the_call_are_taken(self):
        for t in ["reply to that one saying I'll be there", "read the second one again", "open it", "delete them",
                  "usko reply karo ki main aa raha hoon", "send that file to Rahul", "phir se padho", GOOD]:
            self.assertIsNone(live.task_problem(t), t)
        self.assertIsNotNone(live.task_problem("  "))

    def test_a_leaning_task_reaches_the_runner(self):
        runner = mock.Mock(running=False, stopping=False)
        runner.start.return_value = None
        res = live.run_task(runner, "reply to that one", {})
        self.assertTrue(res["ok"])
        runner.start.assert_called_once_with("reply to that one", {})

    def test_task_end_note_carries_the_answer_for_later_follow_ups(self):
        ev = {"type": "task_end", "task": "List my unread emails", "spoken": "You have 3 unread emails.",
              "summary": {"outcome": "finished", "answer": "- Priya Shah: Dinner on Friday\n- Amazon: shipped"}}
        n = live.note_for(ev)
        self.assertTrue(n["respond"])
        self.assertIn("Priya Shah: Dinner on Friday", n["text"])
        self.assertIn("the rest is on screen", n["text"])

    def test_instructions_say_the_engine_remembers(self):
        cfg = live.session_config()
        self.assertIn("engine remembers", cfg["instructions"])
        self.assertIn("remembers", live.TOOLS[0]["description"])
        self.assertNotIn("Before this call", cfg["instructions"])

    def test_the_call_starts_with_the_engines_conversation(self):
        """Tasks done before the call, on the Mac or the phone, are in the voice model's instructions."""
        from saarthi.conversation import Turn
        bus = EventBus()
        runner = Runner(bus, lambda t, o: o, lambda t, a, io: {}, io_factory=lambda auto: RemoteIO(bus, auto),
                        narrate=False)
        runner.conversation.add(Turn(said="read my first 3 unread emails", route="planner", outcome="finished",
                                     answer="- **Priya Shah**: Dinner on Friday", via="phone"))
        hub = live.LiveHub(bus, runner, Path(tempfile.mkdtemp()), watch=False)
        cfg = hub.start("mac")["session"]
        self.assertIn("Before this call", cfg["instructions"])
        self.assertIn("Priya Shah", cfg["instructions"])
        hub.end()

    def test_clearing_the_conversation_tells_the_voice_model(self):
        self.assertIn("cleared", live.note_for({"type": "conversation", "reason": "button", "turns": []})["text"])
        self.assertIsNone(live.note_for({"type": "conversation", "reason": "turn", "turns": []}))
        self.assertIn("exit full screen", live.note_for({"type": "resolved", "text": "exit full screen"})["text"])


class BridgeToolTests(unittest.TestCase):
    """The Mac: each tool call becomes a bridge command with a ref, answered by an ack."""

    def setUp(self):
        self.release = threading.Event()
        self.answers: list = []
        self.risk = None

    def tearDown(self):
        self.release.set()
        self.lines.close()
        self.t.join(5)

    def bridge(self, risk=None):
        self.b, self.out, self.lines, self.t = start_bridge(blocking_task(self.release, risk, self.answers))
        return self.b

    def ack(self, ref):
        return self.out.wait(lambda e: e["type"] == "ack" and e["ref"] == ref)["result"]

    def test_run_busy_next_status_stop(self):
        self.bridge()
        self.lines.send(cmd="run", via="live", task="open Notes", ref="c1")
        self.assertEqual(self.ack("c1"), {"ok": True, "started": True})
        self.out.wait(lambda e: e["type"] == "task_start")

        self.lines.send(cmd="run", via="live", task="open Safari", ref="c2")
        busy = self.ack("c2")
        self.assertTrue(busy["busy"])
        self.assertEqual(busy["say"], "I'm still on the first one. Stop it, or do this next?")

        self.lines.send(cmd="run", via="live", task="open Safari", when="next", ref="c3")
        self.assertTrue(self.ack("c3")["queued"])
        self.lines.send(cmd="run", via="live", task="open Maps", when="next", ref="c4")
        self.assertIn("Only one task can wait", self.ack("c4")["error"])

        self.lines.send(cmd="status", ref="c5")
        st = self.ack("c5")
        self.assertEqual((st["running"], st["task"], st["waiting"]), (True, "open Notes", "open Safari"))

        self.lines.send(cmd="stop", ref="c6")          # stop_task drops the waiting one too
        self.assertEqual(self.ack("c6")["stopping"], True)
        self.out.wait(lambda e: e["type"] == "task_end")
        self.lines.send(cmd="status", ref="c7")
        self.assertEqual(self.ack("c7"), {"running": False})
        self.assertFalse([e for e in self.out.events if e["type"] == "task_start" and e["task"] == "open Safari"])

    def test_stop_then_next_runs_the_new_task(self):
        """'Stop it and do this instead': stop_task, then run_task(when=next) while the stop takes effect."""
        self.bridge()
        self.lines.send(cmd="run", via="live", task="open Notes", ref="a")
        self.ack("a")
        self.lines.send(cmd="stop", ref="b")
        self.ack("b")
        self.lines.send(cmd="run", via="live", task="open Safari", ref="c")  # when=now, but stopping: it waits
        self.assertTrue(self.ack("c")["queued"])
        self.out.wait(lambda e: e["type"] == "task_start" and e["task"] == "open Safari")

    def test_voice_cannot_approve_a_risky_step(self):
        self.bridge(risk="sends an email")
        self.lines.send(cmd="run", via="live", task="email Rahul the GST invoice", ref="a")
        ask = self.out.wait(lambda e: e["type"] == "confirm")
        self.lines.send(cmd="answer", pending=ask["pending"], approved=True, via="voice", ref="b")
        res = self.ack("b")
        self.assertEqual((res["ok"], res["refused"]), (False, True))
        self.assertEqual(res["error"], VOICE_REFUSED)
        self.assertEqual(res["say"], "This one needs a tap; it's on your screen.")
        self.assertEqual(self.answers, [])                   # still waiting for a click
        self.lines.send(cmd="answer", pending=ask["pending"], approved=True)   # the click
        self.out.wait(lambda e: e["type"] == "answered")
        self.assertEqual(self.answers, [(True, "")])

    def test_voice_answers_a_safe_step(self):
        self.bridge(risk="")
        self.lines.send(cmd="run", via="live", task="open Notes", ref="a", auto=False)
        ask = self.out.wait(lambda e: e["type"] == "confirm")
        self.lines.send(cmd="answer", pending=ask["pending"], approved=False, reason="use Safari", via="voice",
                        ref="b")
        self.assertEqual(self.ack("b"), {"ok": True, "approved": False})
        self.out.wait(lambda e: e["type"] == "answered")
        self.assertEqual(self.answers, [(False, "use Safari")])

    def test_live_start_gives_the_session_and_a_note_reaches_the_app(self):
        self.bridge(risk="sends an email")
        self.lines.send(cmd="live", on=True, model=live.BETTER_MODEL, voice="cedar", cap_minutes=30, ref="s")
        res = self.ack("s")
        self.assertTrue(res["ok"])
        self.assertEqual(res["session"]["model"], live.BETTER_MODEL)
        self.assertEqual(res["session"]["audio"]["output"]["voice"], "cedar")
        self.assertEqual([t["name"] for t in res["session"]["tools"]],
                         ["run_task", "stop_task", "answer_approval", "status"])
        self.lines.send(cmd="run", via="live", task="email Rahul the GST invoice", ref="r")
        note = self.out.wait(lambda e: e["type"] == "live_note" and "Approval needed" in e["text"])
        self.assertIn("needs a tap; it's on your screen", note["text"])
        self.assertTrue(note["respond"])
        self.lines.send(cmd="live", on=False, call=res["call"], ref="e")
        self.assertTrue(self.ack("e")["ok"])
        self.out.wait(lambda e: e["type"] == "live" and e["on"] is False and e["reason"] == "hangup")


class HubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = EventBus()
        self.now = [1_800_000_000.0]
        self.runner = Runner(self.bus, lambda t, o: NS(), lambda *a: {}, lambda auto: RemoteIO(self.bus, auto, echo=False))
        self.hub = live.LiveHub(self.bus, self.runner, Path(self.tmp.name), clock=lambda: self.now[0], watch=False)

    def tearDown(self):
        self.tmp.cleanup()

    def events(self, type_):
        return [e for e in self.bus.since(0, 0) if e["type"] == type_]

    def test_one_live_call_across_mac_and_phone(self):
        mac = self.hub.start("mac")
        phone = self.hub.start("phone:ab12")
        self.assertNotEqual(mac["call"], phone["call"])
        ended = [e for e in self.events("live") if not e["on"]]
        self.assertEqual(len(ended), 1)
        self.assertEqual((ended[0]["call"], ended[0]["reason"], ended[0]["to"]), (mac["call"], "moved", "phone:ab12"))
        self.assertEqual(self.hub.call["id"], phone["call"])
        self.assertTrue(self.hub.usage(mac["call"])["ended"])  # the Mac's call is over: it hangs up
        self.assertTrue(self.hub.usage(phone["call"])["ok"])
        self.assertIn("on your phone", self.hub.session("phone:ab12")["instructions"])

    def test_minutes_cost_and_the_daily_cap(self):
        self.hub.configure(cap_minutes=2)
        c = self.hub.start("mac")["call"]
        usage = {"input_tokens": 1600, "output_tokens": 1200,
                 "input_token_details": {"audio_tokens": 600, "text_tokens": 1000,
                                         "cached_tokens_details": {"audio_tokens": 0, "text_tokens": 800}},
                 "output_token_details": {"audio_tokens": 1200, "text_tokens": 0}}
        self.now[0] += 60
        t = self.hub.usage(c, usage)
        expected = (600 * 10 + 200 * 0.6 + 800 * 0.06 + 1200 * 20) / 1e6
        self.assertAlmostEqual(t["call_cost"], round(expected, 4))
        self.assertEqual(t["call_minutes"], 1.0)
        self.assertFalse(t["cap_reached"])

        self.now[0] += 61  # past 2 minutes: one goodbye, then the front end hangs up
        self.hub.tick()
        self.hub.tick()
        notes = [n for n in self.events("live_note") if n.get("hangup") == "cap"]
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0]["respond"])
        self.hub.end(c, "cap")
        rec = json.loads((Path(self.tmp.name) / "live_usage.jsonl").read_text().splitlines()[-1])
        self.assertEqual((rec["owner"], rec["reason"]), ("mac", "cap"))
        self.assertNotIn("transcript", rec)          # numbers only

        refused = self.hub.start("phone:x")          # the same day: refused on the phone too
        self.assertFalse(refused["ok"])
        self.assertTrue(refused["cap_reached"])
        self.assertIn("Push to talk still works", refused["error"])

    def test_the_narrators_lines_reach_the_voice_model(self):
        self.hub.start("mac")
        self.hub.tick([{"type": "say", "kind": "milestone", "text": "Opening Gmail.", "via": "live"},
                       {"type": "say", "kind": "finding", "text": "First one's from Amagi.", "via": "live"},
                       {"type": "say", "kind": "ack", "text": "", "via": "live"},       # the model says "On it"
                       {"type": "say", "kind": "final", "text": "x", "via": "live"}])   # task_end covers it
        notes = self.events("live_note")
        self.assertEqual(len(notes), 2)
        self.assertTrue(all(n["respond"] for n in notes))
        self.assertIn("Opening Gmail.", notes[0]["text"])
        self.assertIn("one short sentence", notes[1]["text"])

    def test_the_end_note_offers_the_followup_and_what_yes_runs(self):
        note = live.note_for({"type": "task_end", "task": "search for Magnus Carlsen", "spoken": "Here's Magnus Carlsen.",
                              "summary": {"outcome": "finished"},
                              "followup": {"text": "Want me to open his latest game?",
                                           "task": "Open Magnus Carlsen's latest game", "offer": True}})
        self.assertIn("offer: \"Want me to open his latest game?\"", note["text"])
        self.assertIn("call run_task with: \"Open Magnus Carlsen's latest game\"", note["text"])
        fact = live.note_for({"type": "task_end", "task": "t", "summary": {"outcome": "finished"},
                              "followup": {"text": "He's been number one since 2011.", "task": None, "offer": False}})
        self.assertIn("add: \"He's been number one since 2011.\"", fact["text"])
        self.assertNotIn("run_task", fact["text"])

    def test_the_end_note_doesnt_repeat_findings(self):
        note = live.note_for({"type": "task_end", "task": "t", "said_findings": ["a", "b", "c"],
                              "summary": {"outcome": "finished", "answer": "- one\n- two\n- three"}})
        self.assertIn("Don't repeat", note["text"])
        self.assertIn("That's all three; the full text is on screen.", note["text"])

    def test_a_front_end_that_went_away_is_ended(self):
        c = self.hub.start("phone:x")["call"]
        self.now[0] += live.STALE_SECS + 1
        self.hub.tick()
        self.assertIsNone(self.hub.call)
        self.assertEqual([e["reason"] for e in self.events("live") if not e["on"]], ["lost"])
        self.assertTrue(self.hub.usage(c)["ended"])

    def test_engine_events_become_notes(self):
        safe = live.note_for({"type": "confirm", "pending": "confirm-2", "risk": "", "intent": "Open Safari?"})
        self.assertIn("confirm-2", safe["text"])
        self.assertIn("answer_approval", safe["text"])
        risky = live.note_for({"type": "confirm", "pending": "confirm-3", "risk": "sends", "intent": "Send it?"},
                              "phone:x")
        self.assertIn("it's on your phone", risky["text"])
        self.assertFalse(live.note_for({"type": "task_start", "task": "x"})["respond"])
        self.assertIsNone(live.note_for({"type": "step", "n": 1, "text": "Opening Mail", "state": "run"}))
        self.assertIsNone(live.note_for({"type": "log", "text": "planner: 2 calls"}))
        self.assertIsNotNone(live.note_for({"type": "log", "text": "Error: Can't reach OpenAI."}))
        failed = live.note_for({"type": "task_end", "task": "x", "spoken": "That didn't work.",
                                "problem": "Can't reach OpenAI.", "fix": "Check the internet.",
                                "summary": {"outcome": "error"}})
        self.assertIn("Fix: Check the internet.", failed["text"])

    def test_cost_of_a_typical_minute(self):
        """About 20 s of the person and 15 s of Saarthi in a minute, with instructions cached."""
        usage = {"input_token_details": {"audio_tokens": 200 + 400, "text_tokens": 1800,
                                         "cached_tokens_details": {"audio_tokens": 400, "text_tokens": 1600}},
                 "output_token_details": {"audio_tokens": 300, "text_tokens": 40}}
        mini = live.cost(live.DEFAULT_MODEL, usage)
        full = live.cost(live.BETTER_MODEL, usage)
        self.assertLess(mini, full)
        self.assertLess(mini, 0.02)


class PhoneTests(unittest.TestCase):
    """The phone: a client key minted on an authenticated POST; tool calls on the usual endpoints."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = EventBus()
        self.release = threading.Event()
        self.answers: list = []
        self.runner = Runner(self.bus, lambda t, o: NS(), blocking_task(self.release, "sends an email", self.answers),
                             lambda auto: RemoteIO(self.bus, auto, echo=False))
        self.minted: list = []

        def mint(session):
            self.minted.append(session)
            return {"value": "ek_test", "expires_at": 1}
        self.auth = Auth(Path(self.tmp.name) / "sessions.json")
        self.app = srvmod.App(self.runner, self.bus, self.auth, Path(self.tmp.name), set(), False, False, mint=mint)
        self.app.live._watch = False
        self.srv = srvmod.make_server(self.app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        code = self.auth.new_pairing_code()
        status, cookie = self.get(f"/pair?code={code}")
        self.cookie = cookie.split(";")[0]
        self.h = {"X-Saarthi": "1", "Origin": f"http://127.0.0.1:{self.port}", "Host": f"127.0.0.1:{self.port}",
                  "Cookie": self.cookie, "Content-Type": "application/json"}

    def tearDown(self):
        self.release.set()
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path, headers={"Cookie": getattr(self, "cookie", "")})
        r = c.getresponse()
        out = (r.status, r.getheader("Set-Cookie") or r.read().decode())
        c.close()
        return out

    def post(self, path, body, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", path, json.dumps(body), headers=self.h if headers is None else headers)
        r = c.getresponse()
        out = r.status, json.loads(r.read() or b"{}")
        c.close()
        return out

    def test_start_needs_the_same_checks_as_every_post(self):
        self.assertEqual(self.post("/api/live/start", {}, {"Cookie": self.cookie})[0], 403)      # no CSRF header
        self.assertEqual(self.post("/api/live/start", {}, {"X-Saarthi": "1"})[0], 401)          # not paired
        self.assertEqual(self.minted, [])

    def test_start_mints_a_key_with_saarthis_session_and_ends_the_mac_call(self):
        mac = self.app.live.start("mac")
        status, res = self.post("/api/live/start", {})
        self.assertEqual(status, 200)
        self.assertEqual(res["client_secret"], "ek_test")
        self.assertNotIn("session", res)                              # instructions stay on the Mac
        self.assertEqual(self.minted[0]["tools"], live.TOOLS)
        self.assertIn("on your phone", self.minted[0]["instructions"])
        moved = [e for e in self.bus.since(0, 0) if e["type"] == "live" and not e["on"]]
        self.assertEqual(moved[0]["call"], mac["call"])
        status, st = self.get("/api/state")
        self.assertEqual(json.loads(st)["live"]["owner"], "phone")
        status, end = self.post("/api/live/end", {"call": res["call"]})
        self.assertTrue(end["ok"])

    def test_tool_calls_on_the_phone(self):
        _, res = self.post("/api/task", {"task": "  ", "via": "live"})
        self.assertIn("empty", res["error"])
        _, res = self.post("/api/task", {"task": "email Rahul the GST invoice", "via": "live"})
        self.assertEqual(res, {"ok": True, "started": True})
        pending = None
        for _ in range(100):
            asks = [e for e in self.bus.since(0, 0.05) if e["type"] == "confirm"]
            if asks:
                pending = asks[0]["pending"]
                break
        _, res = self.post("/api/answer", {"pending": pending, "approved": True, "via": "voice", "live": True})
        self.assertEqual(res["say"], "This one needs a tap; it's on your phone.")
        self.assertEqual(self.answers, [])
        _, res = self.post("/api/task", {"task": "open Notes", "via": "live"})
        self.assertTrue(res["busy"])
        status, st = self.get("/api/state")
        self.assertEqual(json.loads(st)["live"]["status"]["approval"]["risky"], True)
        _, res = self.post("/api/stop", {"via": "live"})
        self.assertEqual(res["stopping"], True)

    def test_page_may_talk_to_openai_and_nothing_else(self):
        csp = srvmod.SECURITY_HEADERS["Content-Security-Policy"]
        self.assertIn("connect-src 'self' https://api.openai.com;", csp)


if __name__ == "__main__":
    unittest.main()
