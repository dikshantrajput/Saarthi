"""The menu-bar app's bridge: BridgeIO approvals, the JSON-lines protocol, Stop, and keeping
stdout clean. Fake tasks only; nothing touches the Mac or calls an API."""
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from saarthi import errors
from saarthi.bridge import Bridge, BridgeIO, make_bridge_args
from saarthi.remote.session import EventBus

ROOT = Path(__file__).resolve().parent.parent


class Lines:
    """stdin for the bridge: lines pushed by the test; close() is EOF."""
    def __init__(self):
        self.q: queue.Queue = queue.Queue()

    def send(self, **msg):
        self.q.put(json.dumps(msg) + "\n")

    def close(self):
        self.q.put(None)

    def __iter__(self):
        while (line := self.q.get()) is not None:
            yield line


class Out:
    """stdout for the bridge: collects events and lets the test wait for one."""
    def __init__(self):
        self.events: list[dict] = []
        self.cond = threading.Condition()

    def write(self, s):
        with self.cond:
            for line in s.splitlines():
                self.events.append(json.loads(line))
            self.cond.notify_all()

    def flush(self):
        pass

    def wait(self, pred, timeout=5.0) -> dict:
        end = time.time() + timeout
        with self.cond:
            while True:
                for e in self.events:
                    if pred(e):
                        return e
                left = end - time.time()
                if left <= 0:
                    raise AssertionError(f"no matching event; got {[e['type'] for e in self.events]}")
                self.cond.wait(left)


def start(run_task):
    out, lines = Out(), Lines()
    b = Bridge(out, run_task=run_task, make_args=lambda task, opts: opts, runs_dir=Path(tempfile.gettempdir()),
               permissions_fn=lambda: {"accessibility": True, "screen_recording": True})
    t = threading.Thread(target=b.serve, args=(lines,), daemon=True)
    t.start()
    out.wait(lambda e: e["type"] == "ready")
    return b, out, lines, t


class BridgeIOTests(unittest.TestCase):
    """Same rules as ConsoleIO: risky always asks; empty-reason rejection stops the run."""

    def answer_next(self, io, bus, payload):
        def go():
            for _ in range(200):
                events = bus.since(0, timeout=0.05)
                done = {e["pending"] for e in events if e["type"] == "answered"}
                open_ = [e for e in events if e["type"] in ("confirm", "verdict") and e["pending"] not in done]
                if open_ and io.answer(open_[-1]["pending"], payload):
                    return
                time.sleep(0.02)
        threading.Thread(target=go, daemon=True).start()

    def test_safe_action_in_auto_mode_does_not_ask(self):
        bus = EventBus()
        io = BridgeIO(bus, auto=True)
        self.assertEqual(io.confirm("open_app(name='Notes')", ""), (True, ""))
        self.assertFalse([e for e in bus.since(0, 0) if e["type"] == "confirm"])

    def test_risky_action_asks_even_in_auto_mode(self):
        bus = EventBus()
        io = BridgeIO(bus, auto=True)
        self.answer_next(io, bus, {"approved": True})
        self.assertEqual(io.confirm("run_shell('rm x')", "destructive command"), (True, ""))
        ask = [e for e in bus.since(0, 0) if e["type"] == "confirm"][0]
        self.assertEqual(ask["risk"], "destructive command")

    def test_reject_with_and_without_reason(self):
        bus = EventBus()
        io = BridgeIO(bus, auto=False)
        self.answer_next(io, bus, {"approved": False, "reason": "use the menu"})
        self.assertEqual(io.confirm("x", ""), (False, "use the menu"))
        self.answer_next(io, bus, {"approved": False, "reason": "  "})
        self.assertEqual(io.confirm("x", ""), (False, None))

    def test_verdict(self):
        bus = EventBus()
        io = BridgeIO(bus, auto=False)
        self.answer_next(io, bus, {"verdict": "partial"})
        self.assertEqual(io.ask_verdict(), "partial")

    def test_no_answer_in_time_stops_the_run(self):
        io = BridgeIO(EventBus(), auto=False, approval_timeout=0.2)
        self.assertEqual(io.confirm("x", ""), (False, None))

    def test_does_not_print(self):
        with mock.patch("builtins.print") as p:
            BridgeIO(EventBus(), auto=True).say("hello")
        p.assert_not_called()


class ArgsTests(unittest.TestCase):
    def test_flags_and_overrides(self):
        a = make_bridge_args("volume 30", {"auto": True, "dry_run": True, "review": False,
                                           "model": "m1", "effort": "high"})
        self.assertEqual((a.task, a.auto, a.dry_run, a.review, a.model, a.effort),
                         ("volume 30", True, True, False, "m1", "high"))
        with mock.patch.dict(os.environ, {"OPENAI_MODEL": "from-env"}):
            self.assertEqual(make_bridge_args("x", {}).model, "from-env")


class ProtocolTests(unittest.TestCase):
    def test_task_with_an_approval_round_trip(self):
        def run_task(task, opts, io):
            io.say(f"working on {task}")
            ok, why = io.confirm("press(id=2) -> 'Send'", "element looks destructive")
            return {"route": "planner", "outcome": "finished" if ok else "rejected", "final_text": why or ""}

        b, out, lines, t = start(run_task)
        lines.send(cmd="run", task="send it", auto=True)
        ask = out.wait(lambda e: e["type"] == "confirm")
        self.assertEqual(ask["label"], "press(id=2) -> 'Send'")
        self.assertTrue(ask["risk"])
        out.wait(lambda e: e["type"] == "log" and e["text"] == "working on send it")
        lines.send(cmd="answer", pending=ask["pending"], approved=True)
        end = out.wait(lambda e: e["type"] == "task_end")
        self.assertEqual(end["summary"]["outcome"], "finished")
        lines.close()
        t.join(5)
        self.assertFalse(t.is_alive())

    def test_one_task_at_a_time_and_bad_commands(self):
        gate = threading.Event()
        b, out, lines, t = start(lambda task, opts, io: gate.wait(5) and {})
        lines.send(cmd="run", task="first")
        out.wait(lambda e: e["type"] == "task_start")
        lines.send(cmd="run", task="second")
        self.assertIn("already running", out.wait(lambda e: e.get("where") == "run")["text"])
        lines.send(cmd="answer", pending="confirm-99", approved=True)
        out.wait(lambda e: e.get("where") == "answer")
        lines.send(cmd="nope")
        out.wait(lambda e: e.get("where") == "command")
        lines.q.put("not json\n")
        out.wait(lambda e: "bad command line" in e.get("text", ""))
        gate.set()
        out.wait(lambda e: e["type"] == "task_end")
        lines.send(cmd="quit")
        t.join(5)
        self.assertFalse(t.is_alive())

    def test_stop_halts_a_running_task(self):
        def run_task(task, opts, io):
            while True:  # a long task: checks for Stop between steps, like the planner
                io.checkpoint()
                time.sleep(0.02)

        b, out, lines, t = start(run_task)
        lines.send(cmd="run", task="long")
        out.wait(lambda e: e["type"] == "task_start")
        lines.send(cmd="stop")
        end = out.wait(lambda e: e["type"] == "task_end")
        self.assertEqual(end["summary"]["outcome"], "stopped")
        lines.send(cmd="stop")  # nothing running now
        out.wait(lambda e: e.get("where") == "stop")
        lines.close()
        t.join(5)

    def test_stop_unblocks_a_waiting_approval(self):
        b, out, lines, t = start(lambda task, opts, io: {"outcome": str(io.confirm("x", "risky"))})
        lines.send(cmd="run", task="t")
        out.wait(lambda e: e["type"] == "confirm")
        lines.send(cmd="stop")
        end = out.wait(lambda e: e["type"] == "task_end")
        self.assertEqual(end["summary"]["outcome"], "(False, None)")
        lines.close()
        t.join(5)

    def test_app_going_away_stops_the_task(self):
        stopped = threading.Event()

        def run_task(task, opts, io):
            try:
                while True:
                    io.checkpoint()
                    time.sleep(0.02)
            except KeyboardInterrupt:
                stopped.set()
                raise

        b, out, lines, t = start(run_task)
        lines.send(cmd="run", task="long")
        out.wait(lambda e: e["type"] == "task_start")
        lines.close()  # stdin EOF: the app quit or crashed
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertTrue(stopped.is_set())

    def test_status_reports_key_and_permissions(self):
        b, out, lines, t = start(lambda *a: {})
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}):
            lines.send(cmd="status")
            st = out.wait(lambda e: e["type"] == "status")
        self.assertTrue(st["key"])
        self.assertEqual(st["permissions"], {"accessibility": True, "screen_recording": True})
        lines.close()
        t.join(5)

    def test_phone_remote_toggle_shares_the_runner(self):
        from saarthi.remote import server, system
        from saarthi.remote.auth import Auth
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        b, out, lines, t = start(lambda *a: {})
        with mock.patch.object(server, "Auth", lambda: Auth(Path(tmp.name) / "s.json")), \
             mock.patch.object(system, "keep_system_awake", lambda: None), \
             mock.patch.dict(os.environ, {"SAARTHI_PORT": "0"}):
            lines.send(cmd="remote", on=True, mode="local")
            on = out.wait(lambda e: e["type"] == "remote" and e.get("on"), timeout=60)   # slow hostname lookup on CI
            self.assertIn("/pair?code=", on["pairing_url"])
            self.assertIs(b.remote.srv.RequestHandlerClass.app.runner, b.runner)
            lines.send(cmd="remote", on=False)
            out.wait(lambda e: e["type"] == "remote" and not e.get("on"))
            self.assertIsNone(b.remote)
            lines.send(cmd="remote", on=True, mode="lan", allow_users=["a@b.c"])
            err = out.wait(lambda e: e["type"] == "remote" and e.get("error"))
            self.assertIn("--allow-user needs --tailscale", err["error"])
        lines.close()
        t.join(5)


class StdoutStaysCleanTests(unittest.TestCase):
    def test_stray_prints_go_to_stderr(self):
        """Anything the engine, a library or a child process prints must not break the protocol."""
        code = (
            "import os, sys\n"
            "from saarthi import bridge\n"
            "bridge.restart_overlay = lambda: None\n"
            "bridge.permissions = lambda: {'accessibility': True, 'screen_recording': True}\n"
            "orig = bridge.Bridge.serve\n"
            "def serve(self, lines):\n"
            "    print('python noise'); os.system('echo child noise')\n"
            "    orig(self, lines)\n"
            "bridge.Bridge.serve = serve\n"
            "bridge.Bridge.__init__.__defaults__ = (None, bridge.make_bridge_args, None, bridge.permissions, None, None)\n"
            "from saarthi.cli import main; main(['bridge'])\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            p = subprocess.run([sys.executable, "-c", code], input='{"cmd":"ping"}\n', capture_output=True,
                               text=True, timeout=60, cwd=tmp,
                               env={**os.environ, "PYTHONPATH": str(ROOT), "SAARTHI_OVERLAY": "0",
                                    "SAARTHI_RUNS": tmp, "SAARTHI_CONFIG_DIR": tmp})
        self.assertEqual(p.returncode, 0, p.stderr)
        types = [json.loads(line)["type"] for line in p.stdout.splitlines()]
        self.assertEqual(types, ["ready", "pong"])
        self.assertIn("python noise", p.stderr)
        self.assertIn("child noise", p.stderr)


class InAppMessagesTests(unittest.TestCase):
    def test_messages_point_at_the_app(self):
        import openai
        e = openai.OpenAIError("The api_key client option must be set")
        with mock.patch.dict(os.environ, {"SAARTHI_APP": "1"}):
            self.assertIn("Saarthi Settings", errors.friendly(e))
            self.assertIn("turn on Saarthi", errors.screen_permission_help())
        with mock.patch.dict(os.environ, {"SAARTHI_APP": ""}):
            self.assertIn(".env", errors.friendly(e))


class CommandPill(unittest.TestCase):
    def test_debug_mode_off_hides_only_the_command_pill(self):
        from saarthi import overlay_client as fx
        for on, kinds in ((False, ["click"]), (True, ["status", "click"])):
            sent = []
            with mock.patch.object(fx, "SHOW_COMMANDS", on), \
                 mock.patch.object(fx, "send", lambda sent=sent, **m: sent.append(m["t"])):
                fx.status("open app Notes")
                fx.click(1, 2)
            self.assertEqual(sent, kinds)


if __name__ == "__main__":
    unittest.main()


class SpeechTests(unittest.TestCase):
    def test_tts_returns_wav_and_logs_seconds_not_words(self):
        import base64
        import json as _json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            out = Out()
            b = Bridge(out, run_task=lambda *a: {}, runs_dir=Path(tmp), permissions_fn=lambda: {})
            wav = b"RIFF" + b"\0" * 40 + b"\0\1" * 24000   # one second of 24 kHz 16-bit mono
            b.speech = lambda text, voice: wav if voice == "cedar" else b""
            b.handle({"cmd": "tts", "text": "Found 3 unread.", "voice": "cedar", "ref": "t1"})
            ack = out.wait(lambda e: e["type"] == "ack" and e["ref"] == "t1")
            self.assertTrue(ack["result"]["ok"])
            self.assertEqual(base64.b64decode(ack["result"]["wav"]), wav)
            rec = _json.loads((Path(tmp) / "voice_usage.jsonl").read_text().splitlines()[-1])
            self.assertEqual((rec["source"], rec["seconds"], rec["chars"]), ("tts", 1.0, 15))
            self.assertNotIn("unread", _json.dumps(rec))

            def boom(text, voice):
                raise RuntimeError("no network")
            b.speech = boom
            b.handle({"cmd": "tts", "text": "x", "voice": "marin", "ref": "t2"})
            self.assertFalse(out.wait(lambda e: e["type"] == "ack" and e["ref"] == "t2")["result"]["ok"])
