"""`saarthi serve`: control this Mac from your phone.

The server only listens on 127.0.0.1. `--tailscale` publishes it over HTTPS on your tailnet
(your own devices only, never the public internet) with `tailscale serve`. The phone pairs once
with a one-time link; after that every request needs the session cookie.

Defenses:
- POSTs need a custom header plus a same-origin Origin, so other websites can't trigger them.
- Risky actions always need a tap on the phone; no answer in time counts as "no".
- There's one task at a time, a tasks-per-hour limit, and an audit log in runs/remote_audit.jsonl.
- Voice (`POST /api/voice`): the same checks as every POST, a size cap, a recordings-per-hour
  limit; the Mac transcribes, so the API key never leaves it. A spoken "yes" never approves a
  risky step (session.RemoteIO.try_answer).
- Live voice (`POST /api/live/start`): the same checks, plus a calls-per-hour limit. The Mac
  mints a client key that lives KEY_TTL_SECS and is good only for a Realtime call with Saarthi's
  own instructions and tools (saarthi/live.py); the real API key never leaves the Mac. The phone
  talks to OpenAI over WebRTC and sends the model's tool calls back here: /api/task ("via":
  "live"), /api/stop, /api/answer ("via": "voice", so risky steps are refused) and /api/state.
- Modes (saarthi/modes.py): each paired phone keeps its own mode (POST /api/mode {"mode"}), sent
  with each task; tasks from the phone run in it without changing the Mac's setting. /api/state
  says the phone's mode, the Mac's, and whether to show the one-time Screen control card (POST
  /api/mode {"card": "seen"} hides it). POST /api/switch {"mode": "screen"} runs the current task
  again in Screen control (offered when the Mac asks for app permission). GET /api/frame/<id>.jpg:
  an annotated screenshot of the running task (the click marked), announced by "frame" events.
- Conversation and memory: /api/state carries the short-term conversation (the same one the Mac
  uses) and the remembered facts. POST /api/conversation {"clear": true} starts a new
  conversation; POST /api/memory {"op": "list" | "add" | "edit" | "remove" | "clear", "text", "id"}
  edits the facts (bridge.memory_command).
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
import threading
import time
from collections import deque
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from saarthi import __version__, live
from saarthi.modes import MODES, NAMES, PHONE_CARD, WHY, normalize
from saarthi.remote import system
from saarthi.remote.auth import COOKIE, SESSION_IDLE_TTL, Auth
from saarthi.remote.session import EventBus, RemoteIO, Runner

STATIC = Path(__file__).with_name("static")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/live.js": ("live.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/modes.js": ("modes.js", "text/javascript; charset=utf-8"),
    "/modes.css": ("modes.css", "text/css; charset=utf-8"),
    "/manifest.json": ("manifest.json", "application/manifest+json"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}
MAX_BODY = 16 * 1024
MAX_AUDIO = 3 * 1024 * 1024   # a recording: ~60 s of the phone's AAC or Opus is well under this
VOICE_PER_HOUR = 120          # transcriptions cost money: cap them like tasks
LIVE_PER_HOUR = 20            # live calls started from the phone (each mints a client key)
LAN_SESSION_TTL = 12 * 3600  # phones paired over plain-HTTP LAN mode are logged out after 12 hours
SECURITY_HEADERS = {
    # api.openai.com: live voice (WebRTC set-up with a short-lived key the Mac minted)
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; connect-src 'self' https://api.openai.com; "
                               "style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


class App:
    """Everything the request handler needs, in one place."""

    def __init__(self, runner: Runner, bus: EventBus, auth: Auth, runs_dir: Path, allow_users: set[str],
                 live_view: bool, default_auto: bool, lan: bool = False, transcribe=None, live_hub=None,
                 mint=None, mac_mode=None):
        self.runner, self.bus, self.auth = runner, bus, auth
        # () -> the Mac's mode ("fast" | "show" | "screen"): the app's setting, or SAARTHI_MODE for `saarthi serve`
        self.mac_mode = mac_mode or (lambda: normalize(os.environ.get("SAARTHI_MODE")) or "fast")
        self.live = live_hub or live.LiveHub(bus, runner, runs_dir)
        self.mint = mint  # (session) -> {"value", "expires_at"}; None = OpenAI
        self._live_times: deque[float] = deque()
        self.transcribe = transcribe  # (bytes, filename, seconds) -> voice.Transcript; None = OpenAI
        self._voice_times: deque[float] = deque()
        self._voice_lock = threading.Lock()
        self.runs_dir, self.allow_users = runs_dir, allow_users
        self.live_view, self.default_auto = live_view, default_auto
        self.lan = lan  # plain HTTP on the local network (testing only)
        self._shot: tuple[float, bytes] = (0.0, b"")
        self._shot_lock = threading.Lock()
        self._audit_lock = threading.Lock()

    def audit(self, event: str, **kw) -> None:
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **kw}
        with self._audit_lock:
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            with (self.runs_dir / "remote_audit.jsonl").open("a") as f:
                f.write(json.dumps(rec) + "\n")

    def voice_allowed(self) -> bool:
        return self._allowed(self._voice_times, VOICE_PER_HOUR)

    def live_allowed(self) -> bool:
        return self._allowed(self._live_times, LIVE_PER_HOUR)

    def _allowed(self, times: deque, per_hour: int) -> bool:
        with self._voice_lock:
            now = time.time()
            while times and now - times[0] > 3600:
                times.popleft()
            if len(times) >= per_hour:
                return False
            times.append(now)
            return True

    def screenshot(self) -> bytes:
        with self._shot_lock:  # at most ~1.5 captures a second, whatever the phone asks for
            if time.time() - self._shot[0] > 0.7:
                self._shot = (time.time(), system.screenshot_jpeg())
            return self._shot[1]


class Handler(BaseHTTPRequestHandler):
    server_version = "saarthi"
    sys_version = ""
    app: App  # set on the class by make_server

    # ---- plumbing --------------------------------------------------------- #

    def log_message(self, fmt, *args):  # keep the terminal for task output
        pass

    def _send(self, status: int, body: bytes = b"", ctype: str = "application/json",
              headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in {**SECURITY_HEADERS, **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, data: dict, headers: dict | None = None) -> None:
        self._send(status, json.dumps(data).encode(), headers=headers)

    def _token(self) -> str | None:
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return c[COOKIE].value if COOKIE in c else None

    def _ts_user(self) -> str | None:
        # Only `tailscale serve` sets this header. In LAN mode anyone on the Wi-Fi could fake it.
        return None if self.app.lan else self.headers.get("Tailscale-User-Login")

    def _client_ok(self) -> bool:
        """LAN mode: only devices on private (home/office network) addresses may connect."""
        if not self.app.lan or client_allowed_on_lan(self.client_address[0]):
            return True
        self.app.audit("denied", reason="not a private network address", ip=self.client_address[0])
        self._json(403, {"error": "only devices on the local network may connect"})
        return False

    def _who(self) -> dict:
        return {"ip": self.client_address[0], "user": self._ts_user()}

    def _session(self) -> dict | None:
        """The caller's session, or None (after sending 401/403)."""
        if self.app.allow_users and self._ts_user() not in self.app.allow_users:
            self.app.audit("denied", reason="tailscale user not allowed", **self._who())
            self._json(403, {"error": "this Tailscale user is not allowed"})
            return None
        s = self.app.auth.check(self._token())
        if s is not None and s.get("mode") == "lan":
            # a LAN pairing travelled over plain HTTP: never valid outside LAN mode, and short-lived
            if not self.app.lan or time.time() - s["created"] > LAN_SESSION_TTL:
                s = None
        if s is None:
            self._json(401, {"error": "not paired"})
        return s

    def _secure(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "") == "https" or \
            self.headers.get("Host", "").split(":")[0].endswith(".ts.net")

    def _same_origin_post(self) -> bool:
        """Block cross-site requests: a custom header can't be sent cross-origin without a
        CORS preflight (which we never allow), and the Origin must be this host."""
        if self.headers.get("X-Saarthi") != "1":
            return False
        origin = self.headers.get("Origin")
        return origin is None or urlparse(origin).netloc == self.headers.get("Host", "")

    def _body(self) -> dict | None:
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return None
        if n > MAX_BODY:
            return None
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    # ---- GET -------------------------------------------------------------- #

    def do_GET(self):
        if not self._client_ok():
            return
        url = urlparse(self.path)
        if url.path in STATIC_FILES:
            name, ctype = STATIC_FILES[url.path]
            self._send(200, (STATIC / name).read_bytes(), ctype)
            return
        if url.path == "/pair":
            return self._pair(parse_qs(url.query).get("code", [""])[0])
        if url.path == "/api/state":
            session = self._session()
            if session:
                self._json(200, self._state(session))
            return
        if url.path.startswith("/api/frame/") and url.path.endswith(".jpg"):
            if not self._session():
                return
            jpeg = self.app.bus.frame(url.path[len("/api/frame/"):-len(".jpg")])
            if jpeg is None:
                self._json(404, {"error": "that screenshot is gone"})
            elif not self.app.live_view:
                self._json(403, {"error": "live view is turned off (--no-live-view)"})
            else:
                self._send(200, jpeg, "image/jpeg")
            return
        if url.path == "/api/events":
            if self._session():
                since = parse_qs(url.query).get("since", ["0"])[0]
                self._events(int(since) if since.isdigit() else 0)
            return
        if url.path == "/api/screen.jpg":
            if not self._session():
                return
            if not self.app.live_view:
                self._json(403, {"error": "live view is turned off (--no-live-view)"})
                return
            from saarthi.errors import screen_permission_help, screen_recording_allowed
            if not screen_recording_allowed():
                self._json(403, {"error": screen_permission_help()})
                return
            try:
                self._send(200, self.app.screenshot(), "image/jpeg")
            except Exception as e:
                self._json(500, {"error": f"screenshot failed: {e}"})
            return
        self._json(404, {"error": "not found"})

    def _pair(self, code: str) -> None:
        mode = "lan" if self.app.lan else "tailscale" if self._secure() else "local"
        token = self.app.auth.redeem(code, self.headers.get("User-Agent", "?"), self._ts_user(), mode) \
            if code else None
        if token is None:
            self.app.audit("pair_failed", **self._who())
            self._send(403, b"<h1>Pairing link expired or already used.</h1>"
                            b"<p>Press Enter in the saarthi terminal for a new one.</p>",
                       "text/html; charset=utf-8")
            return
        self.app.audit("paired", device=self.headers.get("User-Agent", "?")[:120], **self._who())
        cookie = f"{COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_IDLE_TTL}"
        if self._secure():
            cookie += "; Secure"
        self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": cookie})

    def _mode_state(self, session: dict) -> dict:
        """The phone's mode, the Mac's, the three choices with their why, and the one-time card."""
        mac = self.app.mac_mode()
        phone = normalize(session.get("task_mode"))
        card = PHONE_CARD if (mac == "fast" and phone is None and not session.get("mode_card")) else None
        return {"mode": phone or mac, "mode_chosen": phone is not None, "mac_mode": mac, "mode_card": card,
                "modes": [{"id": m, "name": NAMES[m], "why": WHY[m], "recommended": m == "screen"} for m in MODES]}

    def _task_mode(self, body: dict, session: dict) -> str:
        """What a task from this phone runs in: what it sent, else its saved choice, else the Mac's."""
        return normalize(body.get("mode")) or normalize(session.get("task_mode")) or self.app.mac_mode()

    def _state(self, session: dict | None = None) -> dict:
        from saarthi.macos import frontmost_app, screen_locked
        r = self.app.runner
        return {"version": __version__, "running": r.running, "task": r.task, "last_id": self.app.bus.last_id,
                **self._mode_state(session or {}),
                "locked": screen_locked(), "frontmost": frontmost_app(), "live_view": self.app.live_view,
                "default_auto": self.app.default_auto,
                "talk": r.narrator.level if r.narrator else "normal",
                "followups": r.narrator.followups if r.narrator else "on",
                "voice": self.app.transcribe is not None or bool(os.environ.get("OPENAI_API_KEY")),
                "live": {"available": self.app.mint is not None or bool(os.environ.get("OPENAI_API_KEY")),
                         "call": self.app.live.call["id"] if self.app.live.call else None,
                         "owner": self.app.live.call["owner"].split(":")[0] if self.app.live.call else None,
                         "status": live.status(r), **self.app.live.totals()},
                "conversation": r.conversation.public(),
                "memory": r.memory.facts() if r.memory is not None else None}

    def _events(self, since: int) -> None:
        """Server-sent events: the phone's EventSource reconnects by itself with Last-Event-ID."""
        last = self.headers.get("Last-Event-ID")
        if last and last.isdigit():
            since = int(last)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                events = self.app.bus.since(since, timeout=15)
                if not events:
                    self.wfile.write(b": keep-alive\n\n")
                for ev in events:
                    since = ev["id"]
                    self.wfile.write(f"id: {ev['id']}\ndata: {json.dumps(ev)}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            return

    # ---- POST ------------------------------------------------------------- #

    def do_POST(self):
        if not self._client_ok():
            return
        if not self._same_origin_post():
            self._json(403, {"error": "cross-site request refused"})
            return
        session = self._session()
        if session is None:
            return
        path = urlparse(self.path).path
        if path == "/api/voice":
            return self._voice(session)
        body = self._body()
        if body is None:
            self._json(400, {"error": "bad JSON body"})
            return
        who = {**self._who(), "device": session["id"]}

        if path.startswith("/api/live/"):
            return self._live(path, body, session, who)
        if path == "/api/task" and body.get("via") == "live":
            task = str(body.get("task", ""))
            opts = {"auto": bool(body.get("auto")), "dry_run": False, "via": "live",
                    "mode": self._task_mode(body, session)}
            res = live.run_task(self.app.runner, task, opts, str(body.get("when") or "now"))
            self.app.audit("task", task=task[:300], via="live", ok=res["ok"], error=res.get("error"), **who)
            self._json(200, res)  # the model hears the result, refusals included
        elif path == "/api/task":
            task = str(body.get("task", ""))
            opts = {"auto": bool(body.get("auto")), "dry_run": bool(body.get("dry_run")),
                    "via": "phone-voice" if body.get("via") == "voice" else "phone",
                    "mode": self._task_mode(body, session)}
            err = self.app.runner.start(task, opts)
            self.app.audit("task", task=task[:300], ok=err is None, error=err, **opts, **who)
            self._json(409 if err else 200, {"error": err} if err else {"ok": True})
        elif path == "/api/answer":
            pending = str(body.get("pending", ""))
            # "via": "voice" marks a spoken answer, which risky approvals refuse (session.try_answer)
            payload = {k: body[k] for k in ("approved", "reason", "verdict", "via") if k in body}
            err = self.app.runner.try_answer(pending, payload)
            self.app.audit("answer", pending=pending, **payload, ok=err is None, **who)
            if body.get("live"):  # the voice model's answer_approval: it hears why a risky one was refused
                self._json(200, live.answer_result(err, bool(body.get("approved")), "phone"))
            else:
                self._json(200 if err is None else 410, {"ok": True} if err is None else {"error": err})
        elif path == "/api/mode":
            mode = normalize(body.get("mode"))
            if body.get("mode") is not None and mode is None:
                self._json(400, {"error": "mode must be fast, show or screen"})
                return
            prefs = {"mode_card": "seen"}
            if mode:
                prefs["task_mode"] = mode
            self.app.auth.set_prefs(self._token(), **prefs)
            self.app.audit("mode", mode=mode, card=body.get("card"), **who)
            self._json(200, {"ok": True, **self._mode_state({**session, **prefs})})
        elif path == "/api/switch":
            err = self.app.runner.switch_mode(str(body.get("mode") or "screen"))
            self.app.audit("switch_mode", mode=body.get("mode") or "screen", ok=err is None, **who)
            self._json(409 if err else 200, {"error": err} if err else {"ok": True})
        elif path == "/api/stop":
            res = live.stop_task(self.app.runner)
            self.app.audit("stop", ok=res["ok"], via=body.get("via"), **who)
            self._json(200, res if body.get("via") == "live" else {"ok": res["ok"]})
        elif path == "/api/conversation":
            if body.get("clear"):
                self.app.runner.clear_conversation("phone")
                self.app.audit("conversation_clear", **who)
            self._json(200, {"ok": True, "turns": self.app.runner.conversation.public()})
        elif path == "/api/memory":
            from saarthi.bridge import memory_command
            res = memory_command(self.app.runner.memory, body)
            if body.get("op") not in (None, "list"):
                self.app.audit("memory", op=str(body.get("op"))[:10], ok=(res.get("result") or {}).get("ok"), **who)
            self._json(200, res)
        elif path == "/api/narrator":
            n = self.app.runner.narrator
            self._json(200, n.command(body) if n else {"ok": False, "error": "no narrator"})
        elif path == "/api/logout":
            self.app.auth.revoke(self._token())
            self.app.audit("logout", **who)
            self._json(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})


    def _live(self, path: str, body: dict, session: dict, who: dict) -> None:
        """Live voice from the phone: start (mint a client key), usage (cost so far, cap), end."""
        hub = self.app.live
        if path == "/api/live/start":
            if self.app.mint is None and not os.environ.get("OPENAI_API_KEY"):
                self._json(503, {"error": "Live voice needs an OpenAI API key on the Mac (Saarthi Settings)."})
                return
            if not self.app.live_allowed():
                self._json(429, {"error": f"limit of {LIVE_PER_HOUR} live calls per hour reached"})
                return
            res = hub.start(f"phone:{session['id']}")
            if not res["ok"]:
                self.app.audit("live", ok=False, error=res.get("error"), **who)
                self._json(429 if res.get("cap_reached") else 409, res)
                return
            try:
                key = (self.app.mint or live.mint_client_secret)(res["session"])
            except Exception as e:
                from saarthi.errors import friendly
                hub.end(res["call"], "error")
                self.app.audit("live", ok=False, error=friendly(e)[:200], **who)
                self._json(502, {"error": friendly(e)})
                return
            self.app.audit("live", ok=True, call=res["call"], model=res["model"], **who)
            self._json(200, {"ok": True, "call": res["call"], "model": res["model"], "voice": res["voice"],
                             "client_secret": key["value"], "expires_at": key["expires_at"],
                             "cap_minutes": res["cap_minutes"], "silence_secs": live.SILENCE_HANGUP_SECS,
                             **hub.totals()})
        elif path == "/api/live/usage":
            usage = body.get("usage") if isinstance(body.get("usage"), dict) else None
            tr = body.get("transcription") if isinstance(body.get("transcription"), dict) else None
            self._json(200, hub.usage(str(body.get("call", "")), usage, tr))
        elif path == "/api/live/end":
            res = hub.end(str(body.get("call", "")), str(body.get("reason") or "hangup")[:20])
            if res["ok"]:
                self.app.audit("live_end", call=body.get("call"), reason=body.get("reason"), **res, **who)
            self._json(200, res)
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _voice_body(self) -> tuple[bytes, str, float | None] | None:
        """(audio, filename, seconds) of an upload, or None after sending the error."""
        from saarthi.voice import AUDIO_TYPES, MAX_SECONDS
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        ext = AUDIO_TYPES.get(ctype)
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            n = -1
        if ext is None:
            self._json(415, {"error": f"unsupported audio type {ctype or '(none)'}"})
        elif n <= 0:
            self._json(411, {"error": "the recording is empty or has no length"})
        elif n > MAX_AUDIO:
            self.close_connection = True  # don't read megabytes we will refuse anyway
            self._json(413, {"error": f"recording too large (max {MAX_AUDIO // (1024 * 1024)} MB)"})
        else:
            try:
                secs = float(self.headers.get("X-Audio-Seconds", ""))
            except ValueError:
                secs = None
            if secs is not None and not 0 < secs <= MAX_SECONDS:
                self.close_connection = True
                self._json(413, {"error": f"recordings are limited to {MAX_SECONDS} s"})
                return None
            return self.rfile.read(n), f"speech.{ext}", secs
        return None

    def _voice(self, session: dict) -> None:
        """A recording from the phone: transcribe it here, then do what it says (voice.handle_utterance)."""
        from saarthi import voice
        from saarthi.errors import friendly
        who = {**self._who(), "device": session["id"]}
        upload = self._voice_body()
        if upload is None:
            return
        if not self.app.voice_allowed():
            self._json(429, {"error": f"limit of {VOICE_PER_HOUR} voice requests per hour reached"})
            return
        data, filename, secs = upload
        try:
            t = (self.app.transcribe or voice.transcribe)(data, filename, secs)
        except Exception as e:
            self.app.audit("voice", ok=False, error=friendly(e)[:200], **who)
            self._json(502, {"error": friendly(e)})
            return
        voice.record_usage(self.app.runs_dir, t, "phone")
        result = voice.handle_utterance(self.app.runner, t.text)
        self.app.audit("voice", ok=True, text=t.text[:300], action=result["action"], seconds=t.seconds, **who)
        self._json(200, {**result, "seconds": t.seconds, "cost_usd": t.cost_usd, "languages": t.languages})


def client_allowed_on_lan(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return addr.is_private or addr.is_loopback


def make_server(app: App, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    srv = ThreadingHTTPServer((host, port), handler)
    srv.daemon_threads = True
    return srv


def make_task_args(task: str, opts: dict) -> argparse.Namespace:
    """The same options the terminal command would get, defaults from the environment / .env."""
    from saarthi.cli import build_parser
    argv = [task] + (["--auto"] if opts.get("auto") else []) + (["--dry-run"] if opts.get("dry_run") else [])
    if normalize(opts.get("mode")):
        argv += ["--mode", normalize(opts.get("mode"))]
    return build_parser().parse_args(argv)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="saarthi serve", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=int(os.environ.get("SAARTHI_PORT", "8765")))
    ap.add_argument("--tailscale", action="store_true",
                    help="publish over HTTPS on your tailnet with `tailscale serve` (needed for the phone)")
    ap.add_argument("--lan", action="store_true",
                    help="TESTING ONLY: plain HTTP on your Wi-Fi address, no Tailscale. Anyone on the same "
                         "network can see the traffic; the phone's microphone won't work")
    ap.add_argument("--allow-user", action="append", default=[],
                    help="only this Tailscale login may connect (repeatable), e.g. you@gmail.com")
    ap.add_argument("--approval-timeout", type=float, default=120, help="seconds before an unanswered approval = no")
    ap.add_argument("--max-per-hour", type=int, default=30, help="max tasks started per hour")
    ap.add_argument("--no-live-view", action="store_true", help="never send screenshots to the phone")
    ap.add_argument("--auto", action="store_true", help="pre-tick 'auto-approve safe actions' on the phone")
    ap.add_argument("--ntfy-url", default=os.environ.get("SAARTHI_NTFY_URL"),
                    help="push alerts via ntfy, e.g. https://ntfy.sh/<long-random-topic> (env SAARTHI_NTFY_URL)")
    ap.add_argument("--ntfy-details", action="store_true",
                    help="include what needs approval in push alerts (the ntfy server can read them)")
    ap.add_argument("--revoke-all", action="store_true", help="log out every paired device and exit")
    return ap


class RemoteError(Exception):
    """Why the remote can't start, in one plain sentence (the terminal exits with it; the app shows it)."""


def resolve_network(lan: bool, tailscale: bool, allow_users) -> tuple[str, str | None, str | None]:
    """Where to listen: (bind_host, tailscale binary, tailscale hostname). Raises RemoteError."""
    if lan and tailscale:
        raise RemoteError("Choose one: --lan (plain HTTP on your Wi-Fi) or --tailscale (HTTPS, recommended).")
    if lan and allow_users:
        raise RemoteError("--allow-user needs --tailscale: on the LAN anyone could fake the Tailscale login header.")
    bind_host = "127.0.0.1"
    if lan:
        bind_host = system.lan_ip()
        if not bind_host:
            raise RemoteError("Couldn't find this Mac's Wi-Fi/Ethernet address. Is it connected to a network?")
    ts = name = None
    if tailscale:
        ts = system.tailscale_bin()
        if not ts:
            raise RemoteError("Tailscale isn't installed. Install it (App Store or tailscale.com/download) on this "
                              "Mac and your phone, sign in to the same account on both, then try again.")
        name = system.tailscale_hostname(ts)
        if not name:
            raise RemoteError("Tailscale is installed but not connected. Open Tailscale and sign in, then retry.")
    return bind_host, ts, name


class Remote:
    """A running phone remote: the HTTP server, `tailscale serve` and keep-awake. Used by
    `saarthi serve` and by the menu-bar app's bridge, which shares its Runner with it."""

    def __init__(self, runner: Runner, bus: EventBus, auth: Auth, runs_dir: Path, *, bind_host: str, port: int,
                 ts: str | None, ts_name: str | None, allow_users: set[str], live_view: bool,
                 default_auto: bool, lan: bool, live_hub=None, mac_mode=None):
        self.auth, self.ts, self.lan = auth, ts, lan
        app = App(runner, bus, auth, runs_dir, allow_users, live_view, default_auto, lan=lan, live_hub=live_hub,
                  mac_mode=mac_mode)
        try:
            self.srv = make_server(app, bind_host, port)
        except OSError as e:
            raise RemoteError(f"Can't listen on port {port} ({e.strerror or e}). Is `saarthi serve` already "
                              "running? Stop it, or set another port with SAARTHI_PORT.") from e
        self.public = f"http://{bind_host}:{self.srv.server_address[1]}"
        if ts:
            ok, msg = system.tailscale_serve(ts, self.srv.server_address[1])
            if not ok:
                self.srv.server_close()
                raise RemoteError(f"`tailscale serve` failed: {msg}\nIf HTTPS isn't enabled for your tailnet, "
                                  "turn on MagicDNS and HTTPS certificates in the Tailscale admin console "
                                  "(DNS page), then retry.")
            self.public = f"https://{ts_name}"
        self.awake = system.keep_system_awake()
        self._thread: threading.Thread | None = None

    def pairing_url(self) -> str:
        return f"{self.public}/pair?code={self.auth.new_pairing_code()}"

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        if self._thread is not None:  # serve_forever runs in our thread: ask it to finish
            self.srv.shutdown()
            self._thread = None
        self.srv.server_close()
        if self.ts:
            system.tailscale_unserve(self.ts)
        if self.awake:
            self.awake.terminate()
            self.awake = None


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    auth = Auth()
    if args.revoke_all:
        print(f"Logged out {auth.revoke_all()} device(s).")
        return

    from saarthi.errors import accessibility_help
    from saarthi.keyboard import accessibility_works
    from saarthi.pipeline import quick_route, run_task
    if not accessibility_works():
        print(f"WARNING: {accessibility_help()}\n")

    try:
        bind_host, ts, name = resolve_network(args.lan, args.tailscale, args.allow_user)
    except RemoteError as e:
        sys.exit(str(e))

    bus = EventBus()
    runs_dir = Path(os.environ.get("SAARTHI_RUNS", "runs"))
    notify = system.make_notifier(args.ntfy_url, f"https://{name}/" if ts else None, args.ntfy_details)
    from saarthi.memory import Memory
    runner = Runner(bus, make_task_args, run_task,
                    io_factory=lambda auto: RemoteIO(bus, auto, args.approval_timeout, notify=notify),
                    keep_awake=system.display_awake, max_per_hour=args.max_per_hour, quick=quick_route,
                    memory=Memory())
    try:
        remote = Remote(runner, bus, auth, runs_dir, bind_host=bind_host, port=args.port, ts=ts, ts_name=name,
                        allow_users=set(args.allow_user), live_view=not args.no_live_view,
                        default_auto=args.auto, lan=args.lan, live_hub=live.hub_from_env(bus, runner, runs_dir))
    except RemoteError as e:
        sys.exit(str(e))

    def show_pairing() -> None:
        url = remote.pairing_url()
        print(f"\nPair your phone (link works once, for 10 minutes):\n  {url}")
        system.print_qr(url)

    print(f"saarthi remote on {remote.public}   ({len(auth.sessions)} paired device(s))")
    if args.lan:
        print("\n*** LAN TEST MODE: plain HTTP. Anyone on this Wi-Fi can read what the phone sends and\n"
              "*** receives, including the login cookie. Use it at home only; LAN logins expire in 12 hours.\n"
              "*** The phone must be on the same Wi-Fi. If macOS asks to allow incoming connections, allow.\n"
              "*** The microphone button needs HTTPS: use the keyboard's dictation key instead.")
    elif not ts:
        print("Local only. For your phone: `saarthi serve --tailscale` (or `--lan` to test on your Wi-Fi).")
    show_pairing()
    print("\nPress Enter for a new pairing link, Ctrl+C to stop the server.\n")

    def stdin_loop() -> None:
        for _ in sys.stdin:
            show_pairing()
    threading.Thread(target=stdin_loop, daemon=True).start()

    try:
        remote.srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    finally:
        runner.stop()
        remote.close()
