"""`saarthi bridge`: the engine behind the menu-bar app.

The app starts this as a child process and talks to it in JSON lines, one object per line.

Commands (app -> stdin):
  {"cmd": "run", "task": "...", "auto": bool, "dry_run": bool, "review": bool, "model": "...", "effort": "...",
   "via": "typed" | "voice", "mode": "fast" | "show" | "screen"}   voice: push to talk (the narrator says
        "On it." for those). mode: the Mac's setting (modes.py); a phrase in the task can override it.
  {"cmd": "mode", "mode": "fast" | "show" | "screen"}   the Mac's setting, for the phone page (it shows it
        and offers Screen control). Tasks from the phone run in the phone's own mode, never changing this.
  {"cmd": "switch_mode", "mode": "screen"}            run the current task again in that mode
  {"cmd": "answer", "pending": "confirm-3", "approved": bool, "reason": "..."}   approval card
  {"cmd": "answer", "pending": "verdict-4", "verdict": "y" | "n" | "partial"}    "did it work?"
  {"cmd": "stop"}                                     stop the running task before its next step
  {"cmd": "voice", "id": "v1", "path": "/tmp/x.wav", "seconds": 2.4}   transcribe a recording (OpenAI)
  {"cmd": "voice", "id": "v1", "text": "..."}         already transcribed (Apple's on-device recognizer)
        Either way the engine decides what was meant (saarthi/voice.py handle_utterance) and
        answers with a "heard" event: {"id", "action", "text", "detail", "spoken", ...}.
        action "task" only reports the text: the app shows it, then sends "run" unless cancelled.
        "answer" with "via": "voice" is refused for risky approvals: those need a click.
  {"cmd": "remote", "on": bool, "mode": "tailscale" | "lan" | "local", "allow_users": [...]}
  {"cmd": "pair"}                                     a new one-time pairing link for the phone
  {"cmd": "status"}                                   permissions, key, running task, remote
  {"cmd": "narrator", "level": "chatty" | "normal" | "quiet", "followups": "on" | "offers" | "off",
   "talking": bool, "mic_busy": bool, "clear": true}
        any of these: the talk level and the follow-ups setting (Settings), the person is talking
        (push to talk or live voice activity), another app is using the mic, Esc. See
        saarthi/narrator.py.
  {"cmd": "conversation", "clear": bool}            the short-term conversation (conversation.py):
        answered by a "conversation" event {"turns": [...], "reason"}; clear: the New conversation
        button. The same event comes whenever a task ends or the conversation clears or expires,
        from any device. A turn: {"said", "resolved", "route", "outcome", "final_text", "answer",
        "followup", "offer_task", "via", "ts"}.
  {"cmd": "memory", "op": "list" | "add" | "edit" | "remove" | "clear", "text", "id"}   remembered
        facts (memory.py): answered by a "memory" event {"facts": [{"id", "text", "ts"}], "result"?:
        {"ok", "message"}}. add refuses passwords, codes and card numbers (result says why).
  {"cmd": "quit"}

Live voice (saarthi/live.py). The app owns the microphone and the Realtime connection; the voice
model's tool calls come here as the commands above, each with a "ref" (the tool call's id). A
command with a "ref" is answered by {"type": "ack", "ref", "result": {...}}, which the app hands
back to the model as the tool's output:
  run_task(task, when)        {"cmd": "run", "via": "live", "task", "when": "now" | "next", "ref", ...}
                              refused unless the task stands on its own (live.task_problem); while a
                              task runs: "busy" (ask the person), or queued with when "next"
  stop_task()                 {"cmd": "stop", "ref"}
  answer_approval(id, ...)    {"cmd": "answer", "pending", "approved", "reason", "via": "voice", "ref"}
                              a risky step is refused: it needs a click
  status()                    {"cmd": "status", "ref"}    -> live.status: task, seconds, step, approval
  {"cmd": "live", "on": true, "model", "voice", "cap_minutes", "keywords", "ref"}   start a call (ends
        one on the phone); the ack has "call" and "session" (instructions, tools: send as session.update)
  {"cmd": "live", "on": false, "call", "reason"}     the call ended
  {"cmd": "live_usage", "call", "usage" | "transcription" | neither (heartbeat), "ref"}   cost so far
  {"cmd": "live_settings", "model", "voice", "cap_minutes", "keywords"}   also used by the phone
  {"cmd": "voice_preview", "voice", "ref"}           ack has "wav" (base64) to play: the voice picker
  {"cmd": "tts", "text", "voice", "ref"}             ack has "wav" (base64): a reply said in an OpenAI
        voice outside a live call (Settings > Voice > Speaking voice). Seconds and estimated cost
        go to runs/voice_usage.jsonl (never the text).
While a call is live the bus also carries "live" (a call started or ended, on either device) and
"live_note" events (what the engine tells the voice model: live.note_for).

Events (stdout -> app): every EventBus event (log, step, confirm, verdict, answered, task_start,
task_end, and the narrator's tell, say, say_clear, talk), plus the bridge's own: ready, status,
error, remote, pong, heard. Each has a "type". What to say while a task runs comes only from "say"
events (saarthi/narrator.py): the app speaks those, and nothing else, for a task.
A step is one action in plain words for the timeline: {"n", "text", "state"}, state run, then ok or
fail (also skipped: rejected with a reason; dry: not run in a dry run); "log" lines are the raw detail.
A confirm carries "intent" (one plain question, e.g. "Send the email to Rahul?") and "spoken";
task_end carries "spoken" (the result in one sentence) and "spoken_answer" (the answer, shortened
for reading aloud: up to 3 items, then "The rest is on screen."). Those are the only texts to read
aloud. task_start has "quick" (a rule or recipe: no acknowledgement). task_end may have "followup":
{"text", "task", "offer"}, one useful sentence after the result ("Want me to open his latest
game?"), shown under the result; an offer with a task can be accepted by voice ("yes": the "heard"
event comes back as action "task" with the offered task, which runs like any other) or a click. task_end's "summary" has route, outcome, final_text (one sentence), answer (markdown, empty
unless the task asked for information), wall_secs, model_calls, actions, screenshots, verdict, and
resolved_task when the task leaned on the conversation ("can you do it for me?" -> "exit full screen").
A "resolved" event {"text"} says the same as soon as it is known (before the task ends for "again",
"a little more", "yes"): shown under the person's words.
When a task didn't finish, task_end also has "problem" and "fix" (errors.explain): what went wrong
and one thing to try, in plain words.

Only protocol lines go to stdout: anything else the engine or a library prints goes to stderr,
which the app keeps for its "engine crashed" report. When stdin closes (the app quit or
crashed), the running task is stopped and the bridge exits.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from pathlib import Path

from saarthi import __version__, live
from saarthi.remote.session import EventBus, RemoteIO, Runner

PROTOCOL = 1
DESKTOP_APPROVAL_TIMEOUT = 900  # the person is at the Mac; an approval still can't wait forever
PHONE_APPROVAL_TIMEOUT = 120    # same default as `saarthi serve` while the phone remote is on


class BridgeIO(RemoteIO):
    """The ConsoleIO interface (auto, say, checkpoint, confirm, ask_verdict), answered from the
    menu-bar app. Same rules as ConsoleIO and RemoteIO: risky actions always ask, even in auto
    mode; a rejection with no reason, Stop, or no answer in time stops the run."""

    def __init__(self, bus: EventBus, auto: bool, approval_timeout: float = DESKTOP_APPROVAL_TIMEOUT,
                 notify=None):
        super().__init__(bus, auto, approval_timeout=approval_timeout, verdict_timeout=approval_timeout,
                         notify=notify, echo=False)


def make_bridge_args(task: str, opts: dict):
    """The same options the terminal command would get. Defaults come from the environment the
    app sets (OPENAI_MODEL, SAARTHI_EFFORT, ...); per-task choices from the app win."""
    from saarthi.cli import build_parser
    argv = [task]
    for flag in ("auto", "dry_run", "review", "trust"):
        if opts.get(flag):
            argv.append("--" + flag.replace("_", "-"))
    for opt in ("model", "effort", "max_steps", "screen_steps"):
        if opts.get(opt):
            argv += ["--" + opt.replace("_", "-"), str(opts[opt])]
    from saarthi.modes import normalize
    if normalize(opts.get("mode")):
        argv += ["--mode", normalize(opts.get("mode"))]
    return build_parser().parse_args(argv)


def permissions() -> dict:
    """What this process is allowed to do. The app compares it with its own view: macOS credits
    a child process's permissions to the app that started it."""
    from saarthi.errors import screen_recording_allowed
    from saarthi.keyboard import accessibility_works
    return {"accessibility": accessibility_works(), "screen_recording": screen_recording_allowed()}


def restart_overlay() -> None:
    """Ask a running overlay to quit, so the next one starts with this process's settings
    (recording mode). Never starts one."""
    from saarthi.overlay_client import PORT
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(b'{"t":"quit"}', ("127.0.0.1", PORT))
    except OSError:
        pass


def memory_command(memory, msg: dict) -> dict:
    """Settings > Memory on the Mac and the phone: {"facts", "result"?}. Same for both."""
    if memory is None:
        return {"facts": [], "result": {"ok": False, "message": "Memory is off."}}
    op, text, fid = str(msg.get("op") or "list"), str(msg.get("text") or ""), str(msg.get("id") or "")
    result = None
    if op == "add":
        ok, message = memory.add(text)
        result = {"ok": ok, "message": message}
    elif op == "edit":
        ok, message = memory.edit(fid, text)
        result = {"ok": ok, "message": message}
    elif op == "remove":
        result = {"ok": memory.remove(fid), "message": "Forgotten."}
    elif op == "clear":
        result = {"ok": True, "message": f"Forgot {memory.clear()} things."}
    return {"facts": memory.facts(), **({"result": result} if result else {})}


class Bridge:
    def __init__(self, out, run_task=None, make_args=make_bridge_args, runs_dir: Path | None = None,
                 permissions_fn=permissions, transcribe=None, memory=None):
        quick = None
        if run_task is None:
            from saarthi.pipeline import quick_route as quick
            from saarthi.pipeline import run_task
            if memory is None:
                from saarthi.memory import Memory
                memory = Memory()
        self._out, self._out_lock = out, threading.Lock()
        self.runs_dir = runs_dir or Path(os.environ.get("SAARTHI_RUNS", "runs"))
        self.permissions_fn = permissions_fn
        self.bus = EventBus(keep=2000)
        self.runner = Runner(self.bus, make_args, run_task, io_factory=self._make_io, max_per_hour=10**6,
                             quick=quick, memory=memory)
        self.remote = None
        self._notify = None
        self._closed = threading.Event()
        self._pump = threading.Thread(target=self._pump_events, daemon=True)
        self.transcribe = transcribe  # (bytes, filename, seconds) -> voice.Transcript; None = OpenAI
        self._voice_lock = threading.Lock()
        self.live = live.LiveHub(self.bus, self.runner, self.runs_dir)
        self.preview = None  # (voice) -> WAV bytes; None = OpenAI text-to-speech
        self.speech = None   # (text, voice) -> WAV bytes; None = OpenAI text-to-speech (live.speech)
        from saarthi.modes import normalize
        self.mac_mode = normalize(os.environ.get("SAARTHI_MODE")) or "fast"   # the Mac's setting ("mode" command)

    # ---- output ----------------------------------------------------------- #

    def emit(self, type: str, **data) -> None:
        line = json.dumps({"type": type, **data}, ensure_ascii=False)
        with self._out_lock:
            try:
                self._out.write(line + "\n")
                self._out.flush()
            except (BrokenPipeError, ValueError, OSError):  # the app is gone
                self._closed.set()

    def _pump_events(self) -> None:
        last = self.bus.last_id
        while not self._closed.is_set():
            for ev in self.bus.since(last, timeout=0.5):
                last = ev["id"]
                self.emit(**ev)

    def _make_io(self, auto: bool) -> BridgeIO:
        timeout = PHONE_APPROVAL_TIMEOUT if self.remote else DESKTOP_APPROVAL_TIMEOUT
        return BridgeIO(self.bus, auto, approval_timeout=timeout, notify=self._notify)

    # ---- commands --------------------------------------------------------- #

    def status(self) -> dict:
        return dict(running=self.runner.running, task=self.runner.task,
                    key=bool(os.environ.get("OPENAI_API_KEY")), permissions=self.permissions_fn(),
                    remote=self._remote_state(), mode=self.mac_mode)

    def _remote_state(self) -> dict:
        if not self.remote:
            return {"on": False}
        return {"on": True, "public": self.remote.public, "lan": self.remote.lan}

    def ack(self, msg: dict, result: dict) -> None:
        """The answer to a command that came with a "ref" (a live tool call)."""
        if "ref" in msg:
            self.emit("ack", ref=str(msg["ref"]), result=result)

    def handle(self, msg: dict) -> bool:
        """Runs one command. Returns False when the bridge should exit."""
        cmd = msg.get("cmd")
        if cmd == "run":
            opts = {k: msg.get(k) for k in ("auto", "dry_run", "review", "trust", "model", "effort", "via", "mode",
                                          "max_steps", "screen_steps")}
            if not opts.get("mode"):
                opts["mode"] = self.mac_mode
            if msg.get("via") == "live":
                self.ack(msg, live.run_task(self.runner, str(msg.get("task") or ""), opts, str(msg.get("when") or "now")))
                return True
            err = self.runner.start(str(msg.get("task") or ""), opts)
            if err:
                self.emit("error", where="run", text=err)
            self.ack(msg, {"ok": err is None, **({"error": err} if err else {})})
        elif cmd == "answer":
            payload = {k: v for k, v in msg.items() if k not in ("cmd", "pending", "ref")}
            err = self.runner.try_answer(str(msg.get("pending") or ""), payload)
            if "ref" in msg:  # a live tool call: the model hears why, the log doesn't need it
                owner = self.live.call["owner"] if self.live.call else "mac"
                self.ack(msg, live.answer_result(err, bool(msg.get("approved")), owner))
            elif err:
                self.emit("error", where="answer", text=err)
        elif cmd == "mode":
            from saarthi.modes import normalize
            mode = normalize(msg.get("mode"))
            if mode is None:
                self.emit("error", where="mode", text=f"unknown mode {msg.get('mode')!r}")
            else:
                self.mac_mode = mode
                self.ack(msg, {"ok": True, "mode": mode})
        elif cmd == "switch_mode":
            err = self.runner.switch_mode(str(msg.get("mode") or "screen"))
            self.ack(msg, {"ok": err is None, **({"error": err} if err else {})})
            if err and "ref" not in msg:
                self.emit("error", where="switch_mode", text=err)
        elif cmd == "voice":
            # A transcription takes a second or two: never block Stop behind it.
            threading.Thread(target=self.voice, args=(msg,), daemon=True).start()
        elif cmd == "stop":
            if "ref" in msg:
                self.ack(msg, live.stop_task(self.runner))
            elif not self.runner.stop():
                self.emit("error", where="stop", text="No task is running.")
        elif cmd == "remote":
            self.set_remote(bool(msg.get("on")), msg.get("mode") or "tailscale", msg.get("allow_users") or [])
        elif cmd == "pair":
            if self.remote:
                self.emit("remote", **self._remote_state(), pairing_url=self.remote.pairing_url())
            else:
                self.emit("error", where="remote", text="The phone remote is off.")
        elif cmd == "status":
            if "ref" in msg:
                self.ack(msg, live.status(self.runner))
            else:
                self.emit("status", **self.status())
        elif cmd == "live":
            self.live_cmd(msg)
        elif cmd == "live_settings":
            self.configure_live(msg)
        elif cmd == "narrator":
            n = self.runner.narrator
            self.ack(msg, n.command(msg) if n else {"ok": False, "error": "no narrator"})
        elif cmd == "live_usage":
            self.ack(msg, self.live.usage(str(msg.get("call") or ""), msg.get("usage"), msg.get("transcription")))
        elif cmd == "tts":
            threading.Thread(target=self.tts, args=(msg,), daemon=True).start()
        elif cmd == "voice_preview":
            threading.Thread(target=self.voice_preview, args=(msg,), daemon=True).start()
        elif cmd == "conversation":
            if msg.get("clear"):
                self.runner.clear_conversation("button")  # publishes the "conversation" event
            else:
                self.emit("conversation", turns=self.runner.conversation.public(), reason="asked")
        elif cmd == "memory":
            self.emit("memory", **memory_command(self.runner.memory, msg))
        elif cmd == "ping":
            self.emit("pong")
        elif cmd == "quit":
            return False
        else:
            self.emit("error", where="command", text=f"unknown command {cmd!r}")
        return True

    def configure_live(self, msg: dict) -> None:
        cap = msg.get("cap_minutes")
        words = msg.get("keywords")
        self.live.configure(msg.get("model"), msg.get("voice"), float(cap) if cap else None,
                            [str(w) for w in words] if isinstance(words, list) else None)

    def live_cmd(self, msg: dict) -> None:
        if msg.get("on"):
            self.configure_live(msg)
            self.ack(msg, self.live.start("mac"))
        else:
            self.ack(msg, self.live.end(msg.get("call"), str(msg.get("reason") or "hangup")))

    def voice_preview(self, msg: dict) -> None:
        import base64
        try:
            wav = (self.preview or live.preview_voice)(str(msg.get("voice") or live.DEFAULT_VOICE))
            self.ack(msg, {"ok": True, "wav": base64.b64encode(wav).decode()})
        except Exception as e:
            from saarthi.errors import friendly
            self.ack(msg, {"ok": False, "error": friendly(e)})

    def tts(self, msg: dict) -> None:
        import base64
        import time as _time
        try:
            wav = (self.speech or live.speech)(str(msg.get("text") or ""), str(msg.get("voice") or live.DEFAULT_VOICE))
            secs = live.wav_seconds(wav)
            try:
                self.runs_dir.mkdir(parents=True, exist_ok=True)
                with (self.runs_dir / "voice_usage.jsonl").open("a") as f:
                    f.write(json.dumps({"ts": _time.strftime("%Y-%m-%dT%H:%M:%S"), "source": "tts",
                                        "model": live.TTS_MODEL, "seconds": round(secs, 2),
                                        "cost_usd": round(secs / 60 * live.TTS_PER_MINUTE, 6),
                                        "chars": len(str(msg.get("text") or ""))}) + "\n")
            except OSError:
                pass
            self.ack(msg, {"ok": True, "wav": base64.b64encode(wav).decode()})
        except Exception as e:
            from saarthi.errors import friendly
            self.ack(msg, {"ok": False, "error": friendly(e)})

    def voice(self, msg: dict) -> None:
        from saarthi import voice
        vid = str(msg.get("id") or "")
        path = msg.get("path")
        try:
            with self._voice_lock:  # one at a time, in the order spoken
                extra: dict = {}
                if path:
                    p = Path(str(path))
                    data = p.read_bytes()
                    seconds = float(msg["seconds"]) if msg.get("seconds") is not None else None
                    t = (self.transcribe or voice.transcribe)(data, p.name, seconds)
                    voice.record_usage(self.runs_dir, t, "mac")
                    text = t.text
                    extra = dict(seconds=t.seconds, cost_usd=t.cost_usd, languages=t.languages, model=t.model)
                else:
                    text = str(msg.get("text") or "")
                    extra = dict(model="apple-on-device")
                result = voice.handle_utterance(self.runner, text)
        except Exception as e:
            from saarthi.errors import friendly
            why = friendly(e)
            self.emit("heard", id=vid, action="error", text="", detail=why, spoken="Sorry, I couldn't hear that.")
            return
        self.emit("heard", id=vid, **result, **extra)

    def set_remote(self, on: bool, mode: str, allow_users) -> None:
        from saarthi.remote import server, system
        if self.remote:
            self.remote.close()
            self.remote = None
            self._notify = None
            self.runner.keep_awake = None
        if on:
            try:
                bind_host, ts, name = server.resolve_network(mode == "lan", mode == "tailscale", allow_users)
                port = int(os.environ.get("SAARTHI_PORT", "8765"))
                self.remote = server.Remote(
                    self.runner, self.bus, server.Auth(), self.runs_dir, bind_host=bind_host, port=port, ts=ts,
                    ts_name=name, allow_users=set(allow_users), live_view=True, default_auto=False,
                    lan=mode == "lan", live_hub=self.live, mac_mode=lambda: self.mac_mode)
            except server.RemoteError as e:
                self.emit("remote", on=False, error=str(e))
                return
            self.remote.start_background()
            self._notify = system.make_notifier(os.environ.get("SAARTHI_NTFY_URL"),
                                                f"https://{name}/" if ts else None, False)
            self.runner.keep_awake = system.display_awake
            self.emit("remote", **self._remote_state(), pairing_url=self.remote.pairing_url())
        else:
            self.emit("remote", on=False)

    # ---- main loop -------------------------------------------------------- #

    def serve(self, lines) -> None:
        self._pump.start()
        self.emit("ready", protocol=PROTOCOL, version=__version__, python=sys.version.split()[0],
                  pid=os.getpid(), **self.status())
        try:
            for raw in lines:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                    if not isinstance(msg, dict):
                        raise ValueError("not an object")
                except ValueError as e:
                    self.emit("error", where="command", text=f"bad command line: {e}")
                    continue
                try:
                    if not self.handle(msg):
                        break
                except Exception as e:  # a bad command must never take the engine down
                    from saarthi.errors import friendly
                    self.emit("error", where=str(msg.get("cmd")), text=friendly(e))
        finally:
            self.close()

    def close(self) -> None:
        if self.live.call is not None:
            self.live.end(reason="quit")
        self.runner.stop()
        t = self.runner._thread
        if t is not None:
            t.join(timeout=5)  # Stop takes effect at the next step
        if self.remote:
            self.remote.close()
            self.remote = None
        self._closed.set()
        if self._pump.is_alive():
            self._pump.join(timeout=1)


def main(argv: list[str] | None = None) -> None:
    # Keep stdout for protocol lines only: point fd 1 (and anything that inherits it) at stderr.
    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", buffering=1, encoding="utf-8")
    sys.stdout.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    restart_overlay()
    Bridge(out).serve(sys.stdin)
    out.close()
