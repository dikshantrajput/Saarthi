"""Remote control: pairing, auth, cross-site protection, approvals, Stop. Runs a real HTTP
server on a random local port with a fake task runner; nothing touches the Mac."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

from saarthi.remote import server as srvmod
from saarthi.remote.auth import Auth
from saarthi.remote.session import EventBus, RemoteIO, Runner


class RemoteIOTests(unittest.TestCase):
    def answer_when_asked(self, io, bus, payload):
        def go():
            for _ in range(200):
                events = bus.since(0, timeout=0.05)
                closed = {e["pending"] for e in events if e["type"] == "answered"}
                open_ = [e for e in events if e["type"] in ("confirm", "verdict") and e["pending"] not in closed]
                if open_ and io.answer(open_[-1]["pending"], payload):
                    return
                time.sleep(0.02)
        threading.Thread(target=go, daemon=True).start()

    def test_safe_action_in_auto_mode_does_not_ask(self):
        bus = EventBus()
        io = RemoteIO(bus, auto=True, echo=False)
        self.assertEqual(io.confirm("open_app(name='Notes')", ""), (True, ""))
        self.assertEqual([e for e in bus.since(0, 0) if e["type"] == "confirm"], [])

    def test_risky_action_waits_for_phone(self):
        bus = EventBus()
        io = RemoteIO(bus, auto=True, echo=False)
        self.answer_when_asked(io, bus, {"approved": True})
        self.assertEqual(io.confirm("press(id=2) -> 'Send'", "element looks destructive"), (True, ""))

    def test_skip_with_reason_and_deny(self):
        bus = EventBus()
        io = RemoteIO(bus, auto=False, echo=False)
        self.answer_when_asked(io, bus, {"approved": False, "reason": "use the menu"})
        self.assertEqual(io.confirm("x", ""), (False, "use the menu"))
        self.answer_when_asked(io, bus, {"approved": False})
        self.assertEqual(io.confirm("x", ""), (False, None))

    def test_no_answer_means_no(self):
        io = RemoteIO(EventBus(), auto=False, approval_timeout=0.3, echo=False)
        self.assertEqual(io.confirm("x", "risky"), (False, None))

    def test_stop_unblocks_a_waiting_approval_and_checkpoint_raises(self):
        io = RemoteIO(EventBus(), auto=False, approval_timeout=30, echo=False)
        threading.Timer(0.2, io.stop).start()
        t0 = time.time()
        self.assertEqual(io.confirm("x", ""), (False, None))
        self.assertLess(time.time() - t0, 5)
        with self.assertRaises(KeyboardInterrupt):
            io.checkpoint()

    def test_verdict(self):
        bus = EventBus()
        io = RemoteIO(bus, auto=True, echo=False)
        self.answer_when_asked(io, bus, {"verdict": "y"})
        self.assertEqual(io.ask_verdict(), "y")


class RunnerTests(unittest.TestCase):
    def test_one_task_at_a_time_rate_limit_and_stop(self):
        bus = EventBus()
        started = threading.Event()

        def fake_run(task, args, io):
            started.set()
            while True:
                io.checkpoint()
                time.sleep(0.02)

        r = Runner(bus, lambda t, o: NS(), fake_run, lambda auto: RemoteIO(bus, auto, echo=False), max_per_hour=2)
        self.assertIsNone(r.start("a", {}))
        started.wait(2)
        self.assertIn("already running", r.start("b", {}))
        self.assertTrue(r.stop())
        r._thread.join(2)
        end = [e for e in bus.since(0, 0) if e["type"] == "task_end"][-1]
        self.assertEqual(end["summary"]["outcome"], "stopped")
        self.assertIsNone(r.start("c", {}))
        r.stop()
        r._thread.join(2)
        self.assertIn("per hour", r.start("d", {}))
        self.assertEqual(r.start("   ", {}), "empty task")


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = EventBus()
        self.ran = []

        def fake_run(task, args, io):
            self.ran.append((task, io.auto))
            ok, _ = io.confirm("run_shell(command='rm x')", "destructive-looking shell command")
            io.say("approved" if ok else "denied")
            return {"outcome": "finished", "route": "planner"}

        runner = Runner(self.bus, lambda t, o: NS(), fake_run,
                        lambda auto: RemoteIO(self.bus, auto, approval_timeout=5, echo=False))
        self.auth = Auth(Path(self.tmp.name) / "sessions.json")
        app = srvmod.App(runner, self.bus, self.auth, Path(self.tmp.name), set(), live_view=False, default_auto=False)
        self.srv = srvmod.make_server(app, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.runner = runner

    def tearDown(self):
        self.runner.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, cookie=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = dict(headers or {})
        if cookie:
            h["Cookie"] = cookie
        data = None
        if body is not None:
            data = json.dumps(body)
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.status, dict(r.getheaders()), r.read()
        c.close()
        return out

    def pair(self):
        code = self.auth.new_pairing_code()
        status, headers, _ = self.req("GET", f"/pair?code={code}")
        self.assertEqual(status, 303)
        return headers["Set-Cookie"].split(";")[0], code

    def test_page_is_public_but_api_needs_pairing(self):
        status, headers, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"saarthi", body)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        self.assertEqual(self.req("GET", "/api/state")[0], 401)
        self.assertEqual(self.req("GET", "/api/state", cookie="mp_session=guess")[0], 401)

    def test_pairing_code_works_once_and_cookie_is_httponly(self):
        status, headers, _ = self.req("GET", f"/pair?code={self.auth.new_pairing_code()}")
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        cookie, code = self.pair()
        self.assertEqual(self.req("GET", f"/pair?code={code}")[0], 403)   # reused
        self.assertEqual(self.req("GET", "/pair?code=wrong")[0], 403)
        with mock.patch("saarthi.macos.screen_locked", return_value=False), \
             mock.patch("saarthi.macos.frontmost_app", return_value="Finder"):
            status, _, body = self.req("GET", "/api/state", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["running"])
        stored = (Path(self.tmp.name) / "sessions.json").read_text()
        self.assertNotIn(cookie.split("=", 1)[1], stored)                 # only the hash is stored

    def test_posts_need_custom_header_and_same_origin(self):
        cookie, _ = self.pair()
        self.assertEqual(self.req("POST", "/api/task", {"task": "x"}, cookie)[0], 403)
        bad_origin = {"X-Saarthi": "1", "Origin": "https://evil.example"}
        self.assertEqual(self.req("POST", "/api/task", {"task": "x"}, cookie, bad_origin)[0], 403)
        self.assertEqual(self.ran, [])

    def test_task_with_phone_approval_end_to_end(self):
        cookie, _ = self.pair()
        h = {"X-Saarthi": "1", "Origin": f"http://127.0.0.1:{self.port}", "Host": f"127.0.0.1:{self.port}"}
        status, _, _ = self.req("POST", "/api/task", {"task": "clean up", "auto": True}, cookie, h)
        self.assertEqual(status, 200)
        pending = None
        for _ in range(100):
            evs = [e for e in self.bus.since(0, 0.05) if e["type"] == "confirm"]
            if evs:
                pending = evs[0]["pending"]
                break
            time.sleep(0.02)   # since() returns at once when there are older events
        self.assertIsNotNone(pending, "risky step should ask the phone even with auto on")
        status, _, _ = self.req("POST", "/api/answer", {"pending": pending, "approved": True}, cookie, h)
        self.assertEqual(status, 200)
        self.runner._thread.join(3)
        logs = [e["text"] for e in self.bus.since(0, 0) if e["type"] == "log"]
        self.assertIn("approved", logs)
        self.assertEqual(self.ran, [("clean up", True)])
        audit = (Path(self.tmp.name) / "remote_audit.jsonl").read_text()
        self.assertIn('"event": "task"', audit)
        self.assertIn('"event": "answer"', audit)

    def test_phone_talk_level_talking_and_where_a_task_came_from(self):
        cookie, _ = self.pair()
        h = {"X-Saarthi": "1", "Origin": f"http://127.0.0.1:{self.port}", "Host": f"127.0.0.1:{self.port}"}
        status, _, body = self.req("POST", "/api/narrator", {"level": "quiet", "talking": True}, cookie, h)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["quiet"], ["talking"])
        self.assertEqual(self.runner.narrator.level, "quiet")
        self.assertIn("talk", [e["type"] for e in self.bus.since(0, 0)])   # the Mac's picker follows
        self.req("POST", "/api/narrator", {"talking": False}, cookie, h)
        self.assertFalse(self.runner.narrator.hushed())
        status, _, _ = self.req("POST", "/api/task", {"task": "volume 30", "via": "voice"}, cookie, h)
        self.assertEqual(status, 200)
        self.runner._thread.join(3)
        start = next(e for e in self.bus.since(0, 0) if e["type"] == "task_start")
        self.assertEqual(start["via"], "phone-voice")

    def test_logout_revokes_session(self):
        cookie, _ = self.pair()
        h = {"X-Saarthi": "1"}
        self.assertEqual(self.req("POST", "/api/logout", {}, cookie, h)[0], 200)
        self.assertEqual(self.req("GET", "/api/state", cookie=cookie)[0], 401)


if __name__ == "__main__":
    unittest.main()


class LanModeTests(unittest.TestCase):
    def test_only_private_addresses_allowed(self):
        for ip in ["192.168.1.20", "10.0.0.5", "172.16.3.4", "127.0.0.1"]:
            self.assertTrue(srvmod.client_allowed_on_lan(ip), ip)
        for ip in ["8.8.8.8", "100.64.0.1", "not-an-ip"]:
            self.assertFalse(srvmod.client_allowed_on_lan(ip), ip)

    def _serve(self, tmp, lan):
        bus = EventBus()
        runner = Runner(bus, lambda t, o: NS(), lambda *a: {}, lambda auto: RemoteIO(bus, auto, echo=False))
        app = srvmod.App(runner, bus, Auth(Path(tmp) / "s.json"), Path(tmp), set(), False, False, lan=lan)
        srv = srvmod.make_server(app, "127.0.0.1", 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, app

    def _get(self, srv, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        out = r.status, r.getheader("Set-Cookie")
        r.read()
        c.close()
        return out

    def test_lan_login_is_refused_outside_lan_mode_and_ignores_tailscale_header(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch("saarthi.macos.screen_locked", return_value=False), \
             mock.patch("saarthi.macos.frontmost_app", return_value=""):
            srv, app = self._serve(tmp, lan=True)
            code = app.auth.new_pairing_code()
            _, cookie = self._get(srv, f"/pair?code={code}", {"Tailscale-User-Login": "fake@x.com"})
            cookie = cookie.split(";")[0]
            self.assertEqual(self._get(srv, "/api/state", {"Cookie": cookie})[0], 200)
            stored = next(iter(app.auth.sessions.values()))
            self.assertEqual((stored["mode"], stored["user"]), ("lan", None))  # header not trusted on LAN
            srv.shutdown()
            srv.server_close()

            srv2, _ = self._serve(tmp, lan=False)                              # same sessions file
            self.assertEqual(self._get(srv2, "/api/state", {"Cookie": cookie})[0], 401)
            srv2.shutdown()
            srv2.server_close()
