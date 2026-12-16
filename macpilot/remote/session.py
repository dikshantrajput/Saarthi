"""Running tasks for a remote person: an event feed the phone follows, approvals that
wait for a tap on the phone, and a Stop that takes effect at the next step."""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque


class EventBus:
    """Numbered events kept in memory, so a phone that reconnects can catch up."""

    def __init__(self, keep: int = 500):
        self._events: deque[dict] = deque(maxlen=keep)
        self._ids = itertools.count(1)
        self._cond = threading.Condition()

    def publish(self, type: str, **data) -> dict:
        with self._cond:
            ev = {"id": next(self._ids), "type": type, "ts": round(time.time(), 3), **data}
            self._events.append(ev)
            self._cond.notify_all()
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
    def __init__(self, kind: str):
        self.kind = kind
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

    # ---- the ConsoleIO interface ----------------------------------------- #

    def say(self, text: str) -> None:
        if self.echo:
            print(text)
        self.bus.publish("log", text=text)

    def checkpoint(self) -> None:
        if self.stop_event.is_set():
            raise KeyboardInterrupt("stopped from the phone")

    def confirm(self, label: str, risk: str) -> tuple[bool, str | None]:
        if not risk and self.auto:
            return True, ""
        self.checkpoint()
        ans = self._ask("confirm", self.approval_timeout, label=label, risk=risk,
                        notify=("Approval needed" + (f": {risk}" if risk else ""), "Open macpilot to allow or deny."))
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
        p = _Pending(kind)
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
        with self._lock:
            p = self._pending.get(pending_id)
        if p is None:
            return False
        p.answer = payload
        p.done.set()
        return True

    def stop(self) -> None:
        self.stop_event.set()


class Runner:
    """Runs one task at a time in a background thread."""

    def __init__(self, bus: EventBus, make_args, run_task, io_factory, keep_awake=None,
                 max_per_hour: int = 30):
        self.bus = bus
        self.make_args = make_args      # (task, opts) -> argparse.Namespace
        self.run_task = run_task        # pipeline.run_task
        self.io_factory = io_factory    # (auto) -> RemoteIO
        self.keep_awake = keep_awake    # context manager factory, or None
        self.max_per_hour = max_per_hour
        self.io: RemoteIO | None = None
        self.task: str | None = None
        self._thread: threading.Thread | None = None
        self._started: deque[float] = deque()
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, task: str, opts: dict) -> str | None:
        """Returns an error message, or None when the task started."""
        task = (task or "").strip()
        if not task:
            return "empty task"
        if len(task) > 2000:
            return "task is too long (2000 characters max)"
        with self._lock:
            if self.running:
                return "a task is already running; stop it first"
            now = time.time()
            while self._started and now - self._started[0] > 3600:
                self._started.popleft()
            if len(self._started) >= self.max_per_hour:
                return f"limit of {self.max_per_hour} tasks per hour reached"
            self._started.append(now)
            self.io = self.io_factory(bool(opts.get("auto")))
            self.task = task
            self._thread = threading.Thread(target=self._run, args=(task, opts, self.io), daemon=True)
            self._thread.start()
        return None

    def _run(self, task: str, opts: dict, io: RemoteIO) -> None:
        self.bus.publish("task_start", task=task, auto=io.auto, dry_run=bool(opts.get("dry_run")))
        summary: dict = {}
        try:
            args = self.make_args(task, opts)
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
            from macpilot.errors import friendly
            summary = {"outcome": "error", "final_text": friendly(e)}
            io.say(f"Error: {summary['final_text']}")
        finally:
            keep = ("route", "outcome", "final_text", "verdict", "wall_secs", "model_calls", "actions")
            self.bus.publish("task_end", task=task, summary={k: summary.get(k) for k in keep if k in summary})
            self.task = None

    def stop(self) -> bool:
        if self.io is None or not self.running:
            return False
        self.io.stop()
        self.bus.publish("log", text="Stop requested: stopping before the next step.")
        return True

    def answer(self, pending_id: str, payload: dict) -> bool:
        return self.io is not None and self.io.answer(pending_id, payload)
