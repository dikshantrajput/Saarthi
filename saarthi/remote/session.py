"""Running tasks for a remote person: an event feed the phone follows, approvals that
wait for a tap on the phone, and a Stop that takes effect at the next step."""

from __future__ import annotations

import itertools
import sys
import threading
import time
from collections import deque

from saarthi.voice import VOICE_REFUSED, spoken_answer, spoken_confirm, spoken_end


class EventBus:
    """Numbered events kept in memory, so a phone that reconnects can catch up."""

    def __init__(self, keep: int = 500, keep_frames: int = 40):
        self._events: deque[dict] = deque(maxlen=keep)
        self._ids = itertools.count(1)
        self._cond = threading.Condition()
        self._listeners: list = []
        # Annotated screenshots of the running task (JPEG), served at /api/frame/<id>.jpg: the
        # newest keep_frames only, in memory only.
        self._frames: dict[str, bytes] = {}
        self._frame_order: deque[str] = deque()
        self._keep_frames = keep_frames
        self._frame_ids = itertools.count(1)

    def put_frame(self, jpeg: bytes) -> str:
        with self._cond:
            fid = f"f{next(self._frame_ids)}"
            self._frames[fid] = jpeg
            self._frame_order.append(fid)
            while len(self._frame_order) > self._keep_frames:
                self._frames.pop(self._frame_order.popleft(), None)
            return fid

    def frame(self, fid: str) -> bytes | None:
        with self._cond:
            return self._frames.get(fid)

    def listen(self, fn) -> None:
        """fn(event) runs for every event, in the thread that published it, after it is stored.
        It may publish (the narrator does); an exception in it never reaches the publisher."""
        self._listeners.append(fn)

    def publish(self, type: str, **data) -> dict:
        with self._cond:
            ev = {"id": next(self._ids), "type": type, "ts": round(time.time(), 3), **data}
            self._events.append(ev)
            self._cond.notify_all()
        for fn in self._listeners:
            try:
                fn(ev)
            except Exception as e:  # a listener must never break a task
                print(f"event listener failed: {type(e).__name__}: {e}", file=sys.stderr)
        return ev

    def since(self, last_id: int, timeout: float = 15.0) -> list[dict]:
        """Events newer than last_id; waits up to timeout for one to arrive."""
        with self._cond:
            fresh = [e for e in self._events if e["id"] > last_id]
            if not fresh:
                self._cond.wait(timeout)
                fresh = [e for e in self._events if e["id"] > last_id]
            return fresh

    @property
    def last_id(self) -> int:
        with self._cond:
            return self._events[-1]["id"] if self._events else 0


class _Pending:
    def __init__(self, kind: str, data: dict):
        self.kind = kind
        self.risk = data.get("risk") or ""
        self.intent = data.get("intent") or ""
        self.done = threading.Event()
        self.answer: dict = {}


class RemoteIO:
    """Same interface as ConsoleIO (auto, say, checkpoint, confirm, ask_verdict), but the
    person answers from the phone. No answer in time counts as "no" and stops the run."""

    def __init__(self, bus: EventBus, auto: bool, approval_timeout: float = 120,
                 verdict_timeout: float = 600, notify=None, echo: bool = True):
        self.bus, self.auto = bus, auto
        self.approval_timeout, self.verdict_timeout = approval_timeout, verdict_timeout
        self.notify = notify or (lambda title, body: None)
        self.echo = echo
        self.stop_event = threading.Event()
        self._pending: dict[str, _Pending] = {}
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._step_ids = itertools.count(1)
        self.last_step = ""  # the step in progress, in plain words (for "how's it going?")
        self.places: list[str] = []  # apps and sites the task worked in: never named aloud unless asked

    # ---- the ConsoleIO interface ----------------------------------------- #

    def say(self, text: str) -> None:
        if self.echo:
            print(text)
        self.bus.publish("log", text=text)

    def step(self, text: str, state: str = "run", n: int | None = None, **meta) -> int:
        """A step for the timeline: {"type": "step", "n", "text", "state"} (see ConsoleIO.step).
        meta: "app" (where it happens) and "phase" (it starts a new phase), for the narrator."""
        if n is None:
            n = next(self._step_ids)
        if text:
            self.last_step = text
        app = meta.get("app")
        if app and app not in self.places:
            self.places.append(str(app))
        self.bus.publish("step", n=n, text=text, state=state, **{k: v for k, v in meta.items() if v})
        return n

    def resolved(self, text: str) -> None:
        """What a follow-up meant ("can you do it for me?" -> "exit full screen"), shown under the
        person's words."""
        self.bus.publish("resolved", text=text)

    def tell(self, text: str, kind: str = "milestone") -> None:
        """A line for the person while the task runs (the planner's tell_user): shown at once,
        and said aloud when the narrator decides it's worth it."""
        self.bus.publish("tell", kind=kind, text=text)

    def frame(self, jpeg: bytes, n: int, caption: str) -> None:
        """An annotated screenshot of this task (the click marked): stored on the bus, announced as
        {"type": "frame", "frame", "n", "caption", "url"}. The phone shows it under the step."""
        fid = self.bus.put_frame(jpeg)
        self.bus.publish("frame", frame=fid, n=n, caption=caption[:120], url=f"/api/frame/{fid}.jpg")

    def permission(self, app: str, state: str) -> None:
        """macOS is asking (state "asking") or refused ("denied") Saarthi permission to control an
        app. The phone offers to switch this task to Screen control; the Mac shows where to allow it."""
        from saarthi.automation import AUTOMATION_PANE, person_message
        text = (f"The Mac is asking for permission to control {app}. Approve it on the Mac, or switch this "
                f"task to Screen control?") if state == "asking" else person_message(app)
        self.bus.publish("permission", app=app, state=state, text=text, pane=AUTOMATION_PANE)
        self.notify("Saarthi needs permission", f"Control {app}: approve it on the Mac, or switch to Screen control.")

    def mode(self, mode: str, source: str) -> None:
        """The mode this task runs in (modes.py), as soon as it's known."""
        self.bus.publish("mode", mode=mode, source=source)

    def checkpoint(self) -> None:
        if self.stop_event.is_set():
            raise KeyboardInterrupt("stopped from the phone")

    def confirm(self, label: str, risk: str, intent: str = "") -> tuple[bool, str | None]:
        if not risk and self.auto:
            return True, ""
        self.checkpoint()
        intent = intent or "Allow this step?"
        ans = self._ask("confirm", self.approval_timeout, label=label, risk=risk, intent=intent,
                        spoken=spoken_confirm(intent, risk),
                        notify=("Approval needed" + (f": {risk}" if risk else ""), "Open saarthi to allow or deny."))
        if ans is None:
            self.say(f"    no answer in {self.approval_timeout:.0f}s, so not running it; run stopped")
            return False, None
        if ans.get("approved"):
            return True, ""
        reason = (ans.get("reason") or "").strip()
        return False, (reason or None)

    def ask_verdict(self) -> str:
        if self.stop_event.is_set():
            return ""
        ans = self._ask("verdict", self.verdict_timeout, notify=("Task finished", "Did it work?"))
        v = (ans or {}).get("verdict", "")
        return v if v in ("y", "n", "partial") else ""

    # ---- phone side ------------------------------------------------------ #

    def _ask(self, kind: str, timeout: float, notify: tuple[str, str] | None = None, **data) -> dict | None:
        pid = f"{kind}-{next(self._ids)}"
        p = _Pending(kind, data)
        with self._lock:
            self._pending[pid] = p
        self.bus.publish(kind, pending=pid, timeout=timeout, **data)
        if notify:
            self.notify(*notify)
        deadline = time.time() + timeout
        while not p.done.is_set() and not self.stop_event.is_set() and time.time() < deadline:
            p.done.wait(0.25)
        with self._lock:
            self._pending.pop(pid, None)
        answered = p.done.is_set()
        self.bus.publish("answered", pending=pid, result=p.answer if answered else
                         ("stopped" if self.stop_event.is_set() else "timeout"))
        return p.answer if answered else None

    def answer(self, pending_id: str, payload: dict) -> bool:
        return self.try_answer(pending_id, payload) is None

    def try_answer(self, pending_id: str, payload: dict) -> str | None:
        """Answers an open question. Returns None, or why the answer was not taken.

        The voice rule: an answer given by voice ({"via": "voice"}) is accepted for safe
        confirms only. A risky one needs a click or tap, whatever was said, so a TV or a stray
        "yes" can never delete or send anything."""
        with self._lock:
            p = self._pending.get(pending_id)
            if p is None:
                return "That question was already answered or has expired."
            if payload.get("via") == "voice" and (p.kind != "confirm" or p.risk):
                return VOICE_REFUSED if p.risk else "Voice answers only approval questions."
            p.answer = {k: v for k, v in payload.items() if k != "via"}
            p.done.set()
        return None

    def open_confirm(self) -> dict | None:
        """The approval question waiting for an answer, if any: {pending, risk, intent}."""
        with self._lock:
            for pid, p in self._pending.items():
                if p.kind == "confirm" and not p.done.is_set():
                    return {"pending": pid, "risk": p.risk, "intent": p.intent}
        return None

    def stop(self) -> None:
        self.stop_event.set()


class Runner:
    """Runs one task at a time in a background thread. One more can wait its turn
    (enqueue): it starts when the running one ends. Stop drops it."""

    def __init__(self, bus: EventBus, make_args, run_task, io_factory, keep_awake=None,
                 max_per_hour: int = 30, narrate: bool = True, quick=None, conversation=None, memory=None):
        self.bus = bus
        self.make_args = make_args      # (task, opts) -> argparse.Namespace
        self.run_task = run_task        # pipeline.run_task
        self.io_factory = io_factory    # (auto) -> RemoteIO
        self.keep_awake = keep_awake    # context manager factory, or None
        self.max_per_hour = max_per_hour
        # (task, args) -> "rules" | "recipe" | None: a task that ends in about a second gets no "On it."
        self.quick = quick
        self.io: RemoteIO | None = None
        self.task: str | None = None
        self.started_at: float | None = None
        self.via = "typed"   # where the running task came from: typed | voice | live | phone | phone-voice
        self.opts: dict = {}  # the running task's options (mode, auto, ...): "switch to Screen control" reuses them
        self.queued: tuple[str, dict] | None = None   # (task, opts): runs when the current one ends
        self._finishing = False  # the task thread is past its end: a task queued now must start itself
        self._asked_at: float | None = None  # when another task was asked for while one ran (queued or refused)
        self.offer: dict | None = None   # the follow-up offer said last: {"text", "task", "until"}
        self._thread: threading.Thread | None = None
        self._started: deque[float] = deque()
        self._lock = threading.Lock()
        from saarthi.narrator import Narrator
        self.narrator = Narrator(bus) if narrate else None   # what gets said while a task runs
        # The short-term conversation, one for every way in (the Mac, push to talk, live voice, the
        # phone): conversation.py. Long-term memory (memory.py) only when the caller gives one.
        from saarthi.conversation import Conversation
        self.conversation = conversation if conversation is not None else Conversation()
        self.conversation.on_change = lambda turns, reason: bus.publish("conversation", turns=turns, reason=reason)
        self.memory = memory
        if memory is not None:
            memory.on_change = lambda facts: bus.publish("memory", facts=facts)

    def clear_conversation(self, reason: str = "button") -> None:
        self.offer = None
        self.conversation.clear(reason)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def stopping(self) -> bool:
        """Stop was asked for and the task hasn't reached its next step yet."""
        return self.running and self.io is not None and self.io.stop_event.is_set()

    def enqueue(self, task: str, opts: dict) -> str | None:
        """Keep one task to run after the current one. Returns an error, or None. With nothing
        running it simply starts."""
        task = (task or "").strip()
        if not task:
            return "empty task"
        if len(task) > 2000:
            return "task is too long (2000 characters max)"
        with self._lock:
            if self.running:
                if self.queued is not None:
                    return f"one task is already waiting: {self.queued[0]!r}"
                self.queued = (task, dict(opts))
                self._asked_at = time.time()
                self.bus.publish("queued", task=task)
                if self._finishing and self._thread is not None:
                    threading.Thread(target=self._start_queued, args=(self._thread,), daemon=True).start()
                return None
        return self.start(task, opts)

    def clear_queue(self) -> bool:
        with self._lock:
            had, self.queued = self.queued is not None, None
        if had:
            self.bus.publish("queued", task=None)
        return had

    def _start_queued(self, previous: threading.Thread) -> None:
        previous.join()
        with self._lock:
            nxt, self.queued = self.queued, None
        if nxt is None:
            return
        self.bus.publish("queued", task=None)
        err = self.start(*nxt)
        if err:
            self.bus.publish("log", text=f"The waiting task didn't start: {err}")

    def start(self, task: str, opts: dict) -> str | None:
        """Returns an error message, or None when the task started."""
        task = (task or "").strip()
        if not task:
            return "empty task"
        if len(task) > 2000:
            return "task is too long (2000 characters max)"
        with self._lock:
            if self.running:
                self._asked_at = time.time()
                return "a task is already running; stop it first"
            now = time.time()
            while self._started and now - self._started[0] > 3600:
                self._started.popleft()
            if len(self._started) >= self.max_per_hour:
                return f"limit of {self.max_per_hour} tasks per hour reached"
            self._started.append(now)
            self.io = self.io_factory(bool(opts.get("auto")))
            self.task = task
            self.started_at = now
            self.offer = None  # a new task: the last offer is out of date
            self.via = str(opts.get("via") or "typed")
            self.opts = dict(opts)
            self._finishing = False
            self._thread = threading.Thread(target=self._run, args=(task, opts, self.io), daemon=True)
            self._thread.start()
        return None

    def _run(self, task: str, opts: dict, io: RemoteIO) -> None:
        via = str(opts.get("via") or "typed")
        args, args_error, quick = None, None, False
        try:
            args = self.make_args(task, opts)
            if hasattr(args, "__dict__"):  # an argparse.Namespace (tests may pass a plain dict)
                args.conversation, args.memory, args.via = self.conversation, self.memory, via
            quick = bool(self.quick and not opts.get("dry_run") and self.quick(task, args))
        except Exception as e:  # reported below, after task_start, like any other failure
            args_error = e
        self.bus.publish("task_start", task=task, auto=io.auto, dry_run=bool(opts.get("dry_run")), via=via,
                         quick=quick)
        summary: dict = {}
        try:
            if args_error is not None:
                raise args_error
            if self.keep_awake:
                with self.keep_awake():
                    summary = self.run_task(task, args, io) or {}
            else:
                summary = self.run_task(task, args, io) or {}
        except KeyboardInterrupt:
            summary = {"outcome": "stopped"}
            io.say("Stopped.")
        except SystemExit as e:  # e.g. the Accessibility check
            summary = {"outcome": "error", "final_text": str(e)}
            io.say(f"Error: {e}")
        except Exception as e:
            from saarthi.errors import friendly
            summary = {"outcome": "error", "final_text": friendly(e)}
            io.say(f"Error: {summary['final_text']}")
        finally:
            keep = ("route", "outcome", "final_text", "answer", "verdict", "wall_secs", "model_calls", "actions",
                    "screenshots", "resolved_task", "mode", "receipt", "permission", "settings_pane")
            from saarthi.errors import explain
            from saarthi.narrator import BUSY_SECS, DEFAULT_FOLLOWUPS, OFFER_SECS, pick_followup
            problem, fix = explain(summary.get("outcome") or "", summary.get("final_text") or "")
            said = self.narrator.said_findings() if self.narrator else []
            spoken = spoken_end(summary, task, io.places)
            # The person is busy: they asked for something else while this ran, just now.
            busy = self.queued is not None or (
                self._asked_at is not None and time.time() - self._asked_at < BUSY_SECS)
            followup = pick_followup(summary, self.narrator.followups if self.narrator else DEFAULT_FOLLOWUPS, busy)
            if followup and followup["offer"]:
                self.offer = {**followup, "until": time.time() + OFFER_SECS}
            self.bus.publish("task_end", task=task, summary={k: summary.get(k) for k in keep if k in summary},
                             spoken=spoken, spoken_answer=spoken_answer(summary.get("answer") or ""),
                             problem=problem, fix=fix, via=via, said_findings=said,
                             findings=self.narrator.findings() if self.narrator else [],
                             **({"followup": followup} if followup else {}))
            with self._lock:
                self.task = None
                self._finishing = True
                spawn = self.queued is not None
            if spawn:
                threading.Thread(target=self._start_queued, args=(threading.current_thread(),), daemon=True).start()

    def pending_offer(self) -> dict | None:
        """The follow-up offer a spoken "yes" would accept now: {"text", "task", "until"}, or None.
        Just after the task: the offer said. Later, while the conversation lasts: its last turn's offer."""
        if self.running:
            return None
        o = self.offer
        if o is not None and time.time() <= o["until"]:
            return o
        last = self.conversation.last()
        if last is not None and last.offer_task:
            return {"text": last.followup, "task": last.offer_task, "until": time.time()}
        return None

    def switch_mode(self, mode: str) -> str | None:
        """Run the current task again in another mode (the phone's "Switch" to Screen control while
        the Mac waits for a permission click). Stops it at its next step, then starts it again with
        the same options and the new mode. Returns an error, or None."""
        from saarthi.modes import normalize
        mode = normalize(mode)
        if mode is None:
            return "unknown mode"
        with self._lock:
            if not self.running or self.task is None:
                return "No task is running."
            task, opts = self.task, {**self.opts, "mode": mode}
        self.stop()
        self.bus.publish("log", text=f"Switching this task to {mode} mode.")
        return self.enqueue(task, opts)

    def stop(self) -> bool:
        """Stops the running task before its next step, and drops a waiting one."""
        self.clear_queue()
        if self.io is None or not self.running:
            return False
        if self.narrator:
            self.narrator.clear()
        self.io.stop()
        self.bus.publish("log", text="Stop requested: stopping before the next step.")
        return True

    def answer(self, pending_id: str, payload: dict) -> bool:
        return self.try_answer(pending_id, payload) is None

    def try_answer(self, pending_id: str, payload: dict) -> str | None:
        """None when the answer was taken, otherwise why not (see RemoteIO.try_answer)."""
        if self.io is None:
            return "That question was already answered or has expired."
        return self.io.try_answer(pending_id, payload)

    def open_confirm(self) -> dict | None:
        return self.io.open_confirm() if self.io is not None and self.running else None
