"""Voice, phase 1: plain-language approval questions, the spoken yes/no/stop words (English,
Hindi, Hinglish), the voice-approval rule (a spoken "yes" never approves a risky step), the
phone's /api/voice endpoint and the bridge's voice command. No API calls: transcription is faked."""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from fakes import ARGS, FakeAX, FakeClient, Log, SilentIO, call
from test_bridge import start

from saarthi import voice
from saarthi.intents import as_question, describe, describe_screen
from saarthi.planner import run_planner
from saarthi.remote import server as srvmod
from saarthi.remote.auth import Auth
from saarthi.remote.session import EventBus, RemoteIO, Runner
from saarthi.tools import READ_ONLY, TOOLS, label_for

RISK = "destructive-looking shell command"


def wait_for(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("timed out")


# ---- readable approvals ----------------------------------------------------------------- #

class Intents(unittest.TestCase):
    ACTION_TOOLS = [t["name"] for t in TOOLS if t["name"] not in READ_ONLY | {"done"}]
    SAMPLE = {"command": "rm ~/Desktop/old.txt", "script": 'tell application "Mail" to send outgoing message 1',
              "name": "Notes", "url": "mailto:rahul@example.com", "path": "File > Export…", "app": "Keynote",
              "id": 2, "text": "Groceries", "submit": True, "combo": "cmd+n", "key": "next", "browser": None}

    def test_every_action_tool_gets_a_question_without_a_model_intent(self):
        for name in self.ACTION_TOOLS:
            props = next(t for t in TOOLS if t["name"] == name)["parameters"]["properties"]
            a = {k: self.SAMPLE[k] for k in props if k in self.SAMPLE}
            q = describe(name, a, FakeAX().label_of)
            self.assertTrue(q.endswith("?") and len(q) > 5, (name, q))
            self.assertNotIn("(", q, f"{name}: raw call leaked into the question: {q}")

    def test_templates(self):
        lab = FakeAX().label_of
        self.assertEqual(describe("open_app", {"name": "Notes"}), "Open Notes?")
        self.assertEqual(describe("press", {"id": 2}, lab), "Press “Send”?")
        self.assertEqual(describe("open_url", {"url": "mailto:rahul@example.com"}), "Start an email to rahul@example.com?")
        self.assertEqual(describe("run_applescript", {"script": 'tell application "Mail" to activate'}),
                         "Run an AppleScript that controls Mail?")
        self.assertEqual(describe("media_key", {"key": "play_pause"}), "Play or pause what's playing?")
        self.assertEqual(describe_screen("click", {"coordinate": [10, 20]}), "Click on the screen at 10, 20?")
        self.assertEqual(describe_screen("keypress", {"keys": ["cmd", "q"]}), "Press cmd+q?")

    def test_the_planners_intent_wins_and_is_kept_short(self):
        a = {"script": "tell application \"Mail\" ...", "intent": "send an email to Rahul with report.pdf attached."}
        self.assertEqual(describe("run_applescript", a), "Send an email to Rahul with report.pdf attached?")
        self.assertLessEqual(len(as_question("word " * 100)), 140)
        self.assertEqual(as_question("a\nb  c"), "A b c?")

    def test_intent_is_on_the_calls_templates_cant_describe_and_required(self):
        for t in TOOLS:
            p = t["parameters"]
            if t["name"] in ("run_shell", "run_applescript", "press", "press_menu", "key"):
                self.assertIn("intent", p["properties"], t["name"])
            self.assertEqual(sorted(p["required"]), sorted(p["properties"]))  # strict mode

    def test_raw_label_leaves_the_intent_out(self):
        self.assertEqual(label_for("run_shell", {"command": "ls", "intent": "List files"}, None),
                         "run_shell(command='ls')")

    def test_planner_passes_the_intent_to_the_approval(self):
        io = SilentIO()
        client = FakeClient([[call("run_shell", 1, command="rm ~/Desktop/a.txt",
                                   intent="Delete a.txt from the Desktop")]])
        run_planner("delete a.txt", ARGS, Log(), io=io, client=client, ax=FakeAX())
        self.assertEqual(io.intents, ["Delete a.txt from the Desktop?"])
        self.assertEqual(io.asked, ["run_shell(command='rm ~/Desktop/a.txt')"])

    def test_confirm_event_carries_intent_and_spoken_text(self):
        bus = EventBus()
        io = RemoteIO(bus, auto=False, approval_timeout=0.2, echo=False)
        io.confirm("run_shell(command='rm x')", RISK, "Delete x?")
        ev = next(e for e in bus.since(0, 0) if e["type"] == "confirm")
        self.assertEqual(ev["intent"], "Delete x?")
        self.assertEqual(ev["spoken"], "Delete x? This one needs a click or tap.")
        io.confirm("open_app(name='Notes')", "", "Open Notes?")
        ev = [e for e in bus.since(0, 0) if e["type"] == "confirm"][-1]
        self.assertEqual(ev["spoken"], "Open Notes? Say yes or no.")


# ---- what gets spoken -------------------------------------------------------------------- #

class Spoken(unittest.TestCase):
    def test_results_are_one_sentence_and_never_the_log(self):
        self.assertEqual(voice.spoken_end({"outcome": "finished", "route": "planner",
                                           "final_text": "Opened Notes. Then I typed a lot of things."}),
                         "Opened Notes.")
        self.assertEqual(voice.spoken_end({"outcome": "finished", "route": "recipe",
                                           "final_text": "replayed 3 saved step(s)"}), "Done.")
        self.assertEqual(voice.spoken_end({"outcome": "stopped"}), "Stopped.")
        self.assertTrue(voice.spoken_end({"outcome": "error", "final_text": "No key."}).startswith("That didn't work."))
        self.assertLessEqual(len(voice.spoken_end({"outcome": "finished", "final_text": "x" * 900})), 160)

    def test_task_end_event_has_spoken_result_not_logs(self):
        bus = EventBus()

        def run(task, args, io):
            io.say("  [ai 1] 2.1s, 3 call(s)")
            return {"outcome": "finished", "route": "planner", "final_text": "Muted the volume."}

        r = Runner(bus, lambda t, o: NS(), run, lambda auto: RemoteIO(bus, auto, echo=False))
        r.start("mute", {})
        r._thread.join(3)
        end = next(e for e in bus.since(0, 0) if e["type"] == "task_end")
        self.assertEqual(end["spoken"], "Muted the volume.")


# ---- yes / no / stop in English, Hindi and Hinglish ------------------------------------- #

class Words(unittest.TestCase):
    def test_yes(self):
        for s in ["Yes.", "yeah", "OK!", "haan", "Haan ji", "theek hai", "kar do", "हाँ", "जी हाँ", "ठीक है",
                  "Saarthi, yes please", "हां।"]:
            self.assertEqual(voice.command(s, running=True), "yes", s)

    def test_no(self):
        for s in ["No.", "nope", "nahi", "Nahin", "mat karo", "rehne do", "नहीं", "मत करो"]:
            self.assertEqual(voice.command(s, running=True), "no", s)

    def test_stop(self):
        for s in ["stop", "Stop!", "ruko", "ruk jao", "bas", "bas karo", "band karo", "रुको", "बस करो"]:
            self.assertEqual(voice.command(s, running=True), "stop", s)
        self.assertEqual(voice.command("stop the music", running=True), "stop")   # stopping is always safe
        self.assertEqual(voice.command("stop the music", running=False), "")      # ...but idle, it's a task

    def test_what_gpt_transcribe_actually_wrote(self):
        """Outputs seen from the real API (scripts/voice_check.py, Dec 2026): Devanagari with a danda,
        and spelling variants (रूको with a long u)."""
        self.assertEqual(voice.command("रूको।", running=True), "stop")
        self.assertEqual(voice.command("हाँ।", running=True), "yes")
        self.assertEqual(voice.command("हां", running=True), "yes")
        self.assertEqual(voice.command("नहि", running=True), "no")
        self.assertEqual(voice.command("Notes में एक नोट बनाओ groceries नाम का।", running=False), "")

    def test_hinglish_tasks_are_not_commands(self):
        for s in ["notes kholo", "Rahul ko report.pdf mail kar do", "WhatsApp pe Mummy ko haan bol do",
                  "volume 30 kar do", "नोट्स खोलो", "no wifi? turn it on", "yes bank ka app kholo"]:
            self.assertEqual(voice.command(s, running=False), "", s)


# ---- the voice-approval rule ------------------------------------------------------------- #

class VoiceApprovalRule(unittest.TestCase):
    def ask(self, risk):
        """A task whose single step needs approval; returns (runner, bus, result holder)."""
        bus = EventBus()
        result = {}

        def run(task, args, io):
            result["answer"] = io.confirm("run_shell(command='rm x')" if risk else "open_app(name='Notes')",
                                          risk, "Delete x?" if risk else "Open Notes?")
            return {"outcome": "finished"}

        r = Runner(bus, lambda t, o: NS(), run, lambda auto: RemoteIO(bus, auto, approval_timeout=5, echo=False))
        r.start("t", {})
        wait_for(r.open_confirm)
        return r, bus, result

    def test_risky_confirm_rejects_a_voice_yes(self):
        r, bus, result = self.ask(RISK)
        pid = r.open_confirm()["pending"]
        self.assertEqual(r.try_answer(pid, {"approved": True, "via": "voice"}), voice.VOICE_REFUSED)
        self.assertEqual(r.try_answer(pid, {"approved": False, "via": "voice"}), voice.VOICE_REFUSED)
        self.assertIsNotNone(r.open_confirm(), "the question must stay open for a click")
        self.assertNotIn("answer", result)
        self.assertIsNone(r.try_answer(pid, {"approved": True}))   # a click still works
        r._thread.join(3)
        self.assertEqual(result["answer"], (True, ""))

    def test_spoken_yes_on_a_risky_step_is_refused_end_to_end(self):
        r, bus, result = self.ask(RISK)
        for said in ("yes", "haan", "हाँ", "haan kar do"):
            out = voice.handle_utterance(r, said)
            self.assertEqual(out["action"], "refused", said)
            self.assertIn("click", out["spoken"])
        self.assertNotIn("answer", result)
        r.stop()
        r._thread.join(3)

    def test_safe_confirm_takes_voice_yes_and_no(self):
        r, _, result = self.ask("")
        self.assertEqual(voice.handle_utterance(r, "haan ji")["action"], "answered")
        r._thread.join(3)
        self.assertEqual(result["answer"], (True, ""))
        r, _, result = self.ask("")
        self.assertEqual(voice.handle_utterance(r, "nahi")["action"], "answered")
        r._thread.join(3)
        self.assertEqual(result["answer"], (False, None))  # a spoken no stops the run

    def test_stop_while_running_and_talk_while_running(self):
        r, _, result = self.ask("")
        self.assertEqual(voice.handle_utterance(r, "open safari")["action"], "ignored")
        self.assertEqual(voice.handle_utterance(r, "ruko")["action"], "stop")
        r._thread.join(3)
        self.assertEqual(result["answer"], (False, None))

    def test_idle(self):
        r = Runner(EventBus(), lambda t, o: NS(), lambda *a: {}, lambda auto: RemoteIO(EventBus(), auto, echo=False))
        self.assertEqual(voice.handle_utterance(r, "Rahul ko report.pdf bhej do"),
                         {"action": "task", "text": "Rahul ko report.pdf bhej do", "detail": "", "spoken": ""})
        self.assertEqual(voice.handle_utterance(r, "yes")["action"], "ignored")
        self.assertEqual(voice.handle_utterance(r, "stop")["action"], "ignored")
        self.assertEqual(voice.handle_utterance(r, " . ")["action"], "empty")


# ---- transcription request (fake client) -------------------------------------------------- #

class FakeAudio:
    def __init__(self, text, usage=None, languages=None):
        self.text, self.usage, self.languages, self.calls = text, usage, languages or [], []
        self.audio = self
        self.transcriptions = self

    def create(self, **kw):
        self.calls.append(kw)
        u = None if self.usage is None else NS(model_dump=lambda: self.usage)
        return NS(text=self.text, usage=u, languages=[NS(code=c) for c in self.languages])


class Transcription(unittest.TestCase):
    def test_request_for_english_hindi_hinglish_and_names(self):
        client = FakeAudio(" Rahul ko report.pdf WhatsApp pe bhej do ", languages=["hi", "en"],
                           usage={"type": "tokens", "input_tokens": 40, "output_tokens": 12})
        t = voice.transcribe(b"RIFF....", "speech.wav", 4.0, client=client, model_name="gpt-transcribe",
                             keywords=["Rahul", "report.pdf", "Bad<name>", "line\nbreak", "rahul", "WhatsApp"])
        kw = client.calls[0]
        self.assertEqual(kw["model"], "gpt-transcribe")
        self.assertEqual(kw["languages"], ["en", "hi"])
        self.assertEqual(kw["keywords"], ["Rahul", "report.pdf", "Bad name", "line break", "WhatsApp"])
        self.assertIn("Hinglish", kw["prompt"])
        self.assertEqual(kw["file"], ("speech.wav", b"RIFF...."))
        self.assertEqual(t.text, "Rahul ko report.pdf WhatsApp pe bhej do")   # names intact
        self.assertEqual(t.languages, ["hi", "en"])
        self.assertAlmostEqual(t.cost_usd, 4 / 60 * 0.0045, places=6)

    def test_duration_usage_wins_and_old_models_get_no_new_params(self):
        client = FakeAudio("hi", usage={"type": "duration", "seconds": 6.0})
        t = voice.transcribe(b"x", "a.webm", 5.0, client=client, model_name="whisper-1", keywords=["X"])
        self.assertNotIn("languages", client.calls[0])
        self.assertNotIn("keywords", client.calls[0])
        self.assertEqual(t.seconds, 6.0)
        self.assertAlmostEqual(t.cost_usd, 0.0006)

    def test_too_long_is_refused_before_any_call(self):
        client = FakeAudio("x")
        with self.assertRaises(voice.VoiceError):
            voice.transcribe(b"x", "a.wav", voice.MAX_SECONDS + 1, client=client)
        self.assertEqual(client.calls, [])

    def test_own_words_come_first(self):
        with mock.patch.dict(os.environ, {"SAARTHI_VOICE_WORDS": "Rahul, report.pdf\nMummy"}), \
             mock.patch.object(voice, "running_app_names", return_value=["Safari", "Notes"]):
            self.assertEqual(voice.default_keywords(), ["Rahul", "report.pdf", "Mummy", "Safari", "Notes"])

    def test_usage_log(self):
        with tempfile.TemporaryDirectory() as d:
            voice.record_usage(Path(d), voice.Transcript("secret words", "gpt-transcribe", 3.0, 0.000225), "mac")
            rec = json.loads((Path(d) / "voice_usage.jsonl").read_text())
        self.assertEqual(rec["seconds"], 3.0)
        self.assertNotIn("secret", json.dumps(rec))  # what was said isn't kept in the cost log


# ---- the phone: POST /api/voice ------------------------------------------------------------ #

class VoiceEndpoint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = EventBus()
        self.heard = "volume 30"
        self.uploads = []
        self.result = {}

        def fake_run(task, args, io):
            self.result["answer"] = io.confirm("run_shell(command='rm x')", RISK, "Delete x?")
            return {"outcome": "finished"}

        def fake_transcribe(data, filename, seconds):
            self.uploads.append((data, filename, seconds))
            return voice.Transcript(self.heard, "gpt-transcribe", seconds, voice.estimate_cost(seconds, "gpt-transcribe"))

        self.runner = Runner(self.bus, lambda t, o: NS(), fake_run,
                             lambda auto: RemoteIO(self.bus, auto, approval_timeout=5, echo=False))
        self.auth = Auth(Path(self.tmp.name) / "sessions.json")
        app = srvmod.App(self.runner, self.bus, self.auth, Path(self.tmp.name), set(), live_view=False,
                         default_auto=False, transcribe=fake_transcribe)
        self.app = app
        self.srv = srvmod.make_server(app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        code = self.auth.new_pairing_code()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", f"/pair?code={code}")
        self.cookie = c.getresponse().getheader("Set-Cookie").split(";")[0]
        c.close()

    def tearDown(self):
        self.runner.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def post(self, body=b"audio-bytes", ctype="audio/mp4", cookie=True, csrf=True, extra=None, path="/api/voice"):
        h = {"Content-Type": ctype, "X-Audio-Seconds": "2.5", **(extra or {})}
        if cookie:
            h["Cookie"] = self.cookie
        if csrf:
            h["X-Saarthi"] = "1"
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", path, body=body, headers=h)
        r = c.getresponse()
        status, data = r.status, r.read()
        c.close()
        try:
            return status, json.loads(data)
        except ValueError:
            return status, {}

    def test_needs_pairing_and_the_csrf_header(self):
        self.assertEqual(self.post(cookie=False)[0], 401)
        self.assertEqual(self.post(csrf=False)[0], 403)
        self.assertEqual(self.post(extra={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.uploads, [])

    def test_size_type_and_length_limits(self):
        self.assertEqual(self.post(ctype="text/plain")[0], 415)
        self.assertEqual(self.post(ctype="application/json")[0], 415)
        self.assertEqual(self.post(extra={"Content-Length": str(srvmod.MAX_AUDIO + 1)}, body=b"")[0], 413)
        self.assertEqual(self.post(extra={"X-Audio-Seconds": "600"})[0], 413)
        self.assertEqual(self.post(body=b"")[0], 411)
        self.assertEqual(self.uploads, [])

    def test_transcribes_on_the_mac_and_returns_the_task(self):
        self.heard = "Rahul ko report.pdf bhej do"
        status, data = self.post(ctype="audio/webm;codecs=opus")
        self.assertEqual(status, 200)
        self.assertEqual(data["action"], "task")
        self.assertEqual(data["text"], "Rahul ko report.pdf bhej do")
        self.assertEqual(self.uploads, [(b"audio-bytes", "speech.webm", 2.5)])
        self.assertFalse(self.runner.running, "a task only starts after the page shows the transcript")
        audit = (Path(self.tmp.name) / "remote_audit.jsonl").read_text()
        self.assertIn('"event": "voice"', audit)
        self.assertTrue((Path(self.tmp.name) / "voice_usage.jsonl").exists())

    def test_spoken_yes_to_a_risky_step_is_refused(self):
        self.runner.start("clean up", {"auto": True})
        wait_for(self.runner.open_confirm)
        self.heard = "haan"
        status, data = self.post()
        self.assertEqual((status, data["action"]), (200, "refused"))
        self.assertIsNotNone(self.runner.open_confirm())
        self.assertNotIn("answer", self.result)
        # nor via /api/answer with via=voice
        pid = self.runner.open_confirm()["pending"]
        status, data = self.post(json.dumps({"pending": pid, "approved": True, "via": "voice"}).encode(),
                                 "application/json", path="/api/answer")
        self.assertEqual(status, 410)
        self.assertIn("click", data["error"])
        self.heard = "stop"
        self.assertEqual(self.post()[1]["action"], "stop")
        self.runner._thread.join(3)
        self.assertEqual(self.result["answer"], (False, None))

    def test_hourly_limit(self):
        with mock.patch.object(srvmod, "VOICE_PER_HOUR", 2):
            self.assertEqual(self.post()[0], 200)
            self.assertEqual(self.post()[0], 200)
            self.assertEqual(self.post()[0], 429)


# ---- the Mac app: the bridge's voice command ---------------------------------------------- #

class BridgeVoice(unittest.TestCase):
    def test_recording_and_on_device_text(self):
        def run(task, args, io):
            io.confirm("run_shell(command='rm x')", RISK, "Delete x?")
            return {"outcome": "finished"}

        b, out, lines, t = start(run)
        b.transcribe = lambda data, name, secs: voice.Transcript("Notes kholo", "gpt-transcribe", secs, 0.0001)
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            f.write(b"RIFF")
            f.flush()
            lines.send(cmd="voice", id="v1", path=f.name, seconds=1.5)
            heard = out.wait(lambda e: e["type"] == "heard" and e["id"] == "v1")
        self.assertEqual((heard["action"], heard["text"], heard["seconds"]), ("task", "Notes kholo", 1.5))

        lines.send(cmd="run", task="clean up")
        out.wait(lambda e: e["type"] == "confirm")
        lines.send(cmd="voice", id="v2", text="हाँ")     # Apple's recognizer already made the text
        heard = out.wait(lambda e: e["type"] == "heard" and e["id"] == "v2")
        self.assertEqual(heard["action"], "refused")
        pending = out.wait(lambda e: e["type"] == "confirm")["pending"]
        lines.send(cmd="answer", pending=pending, approved=True, via="voice")
        err = out.wait(lambda e: e["type"] == "error" and e["where"] == "answer")
        self.assertIn("click", err["text"])
        lines.send(cmd="voice", id="v3", text="stop")
        self.assertEqual(out.wait(lambda e: e["type"] == "heard" and e["id"] == "v3")["action"], "stop")
        out.wait(lambda e: e["type"] == "task_end")
        lines.close()
        t.join(5)

    def test_transcription_error_is_reported(self):
        b, out, lines, t = start(lambda *a: {})

        def boom(*a):
            raise voice.VoiceError("That recording is 90 s long; the limit is 60 s.")

        b.transcribe = boom
        lines.send(cmd="voice", id="v9", path=__file__, seconds=1)
        heard = out.wait(lambda e: e["type"] == "heard")
        self.assertEqual(heard["action"], "error")
        self.assertIn("limit is 60 s", heard["detail"])
        lines.close()
        t.join(5)


if __name__ == "__main__":
    unittest.main()
