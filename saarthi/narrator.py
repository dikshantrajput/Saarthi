"""What Saarthi says while it works. One narrator in the engine; every front end renders it.

Silence for more than a few seconds feels broken, and narrating every click is annoying. The
narrator turns engine events into a few short lines:

Everything said is about what the person wanted, never how: no app, browser, site, URL, menu or
click unless they named it (voice.mentions_mechanics).

- an acknowledgement at once, with no model call: a chime, plus a varied "Sure." / "On it." /
  "Okay." when the task came by voice (typed tasks get the chime only: the person is at the
  keyboard). None at all for a task that ends in about a second (a rule or a saved recipe:
  task_start "quick"): the result line is enough
- milestones, in goal terms ("Getting your inbox", "Found 3 unread"): the planner states them
  itself (tell_user, kind "milestone"). Steps ("Opening … in Google Chrome") are never said; they
  stay in the on-screen step list. A milestone that names an app or site the person didn't is
  shown, not said
- findings: what the person asked for, delivered early (tell_user, kind "finding")
- "Still <the last milestone>…" ("Still getting your inbox…") when a step runs over
  SLOW_STEP_SECS, once per task; "Still on it." when there was no milestone
- one "this one's taking a bit" line at LONG_TASK_SECS, once per task
- approval questions, and the final line, which skips findings already said aloud
  ("That's all three; the full text is on screen.")
- sometimes one follow-up after the final line (pick_followup): the obvious next step as an
  offer ("Want me to open his latest game?") or one fact that matters. Never for rules or
  recipes, except "What's next?" when they said they had a few things and one is done

Rules: at most one line per gap (the talk level), and at most one line waiting. A newer line
replaces an older unsaid one; findings beat milestones. No milestones before the grace period, so
a short task gets the acknowledgement and the result only. A task from the phone uses the chatty
timings at "normal": the person can't see the Mac, so a little more narration helps. Nothing is said while the person is
talking, or while another app uses the microphone (the Mac app reports both); a new task, Stop or
Esc drops whatever was waiting. Quiet: approvals, errors and the final result only.

Events on the bus:
  {"type": "tell", "kind": "milestone" | "finding" | "slow" | "long", "text"}
        a line to show (pill, timeline, result card). Always published, even when nothing is said.
        The planner's come from the IO (RemoteIO.tell); slow and long ones from here.
  {"type": "say", "kind": "ack" | "milestone" | "finding" | "slow" | "long" | "approval" | "final" | "followup",
   "text", "via", "important", "offer" (followup only: it asks a yes/no question)}
        a line to say aloud. "via" is where the task came from, so the device the person used
        speaks it; in a live call the voice model says it (live.note_for). ack's text is empty for
        a typed task: chime only. important false: the result of a visible task the person asked
        for at the Mac by typing (the screen is the answer): the front end plays the chime and shows
        it, and says it only when set to speak after every task. A followup has the importance of
        the final line before it; front ends say it after a short pause.
  {"type": "say_clear"}     stop talking now and drop anything waiting (the person started
                            talking, another app took the mic, Stop, Esc)
  {"type": "talk", "level", "followups"}   the talk level or the follow-ups setting changed (all
                            front ends show the same settings)
"""

from __future__ import annotations

import random
import threading
import time

from saarthi.voice import _BULLET, mentions_mechanics, spoken_answer

LEVELS = ("chatty", "normal", "quiet")
DEFAULT_LEVEL = "normal"
GAP = {"chatty": 6.0, "normal": 10.0}       # seconds between milestones
GRACE = {"chatty": 4.0, "normal": 6.0}      # no milestones before this: short tasks stay quiet
FINDING_GAP = 3.0       # findings are the point: they only wait for the line before to finish
SLOW_STEP_SECS = 6.0
LONG_TASK_SECS = 30.0
LONG_GIVE_UP_SECS = 45.0  # the long line couldn't be said by then (another line kept it waiting): skip it
STALE_SECS = 12.0       # a milestone not said by then is out of date
TALKING_MAX_SECS = 30.0  # a front end that said "talking" and went quiet: don't stay silent for ever
LONG_RESULT_SECS = 10.0  # a plain result is worth saying after a task this long (the person looked away)
VOICE_VIAS = {"voice", "phone-voice"}
ACK_LINES = ("Sure.", "On it.", "Okay.")
ACK_LINE = ACK_LINES[1]
LONG_LINE = "This one's taking a bit; I'll tell you when it's done."
STILL_LINE = "Still on it."
_RANK = {"slow": 1, "milestone": 2, "finding": 3}  # which waiting line wins
FOLLOWUP_MODES = ("on", "offers", "off")   # off: never; offers: only offers of a next step, no facts
DEFAULT_FOLLOWUPS = "on"
BUSY_SECS = 5.0          # another task asked this soon: the person is busy, no follow-up
OFFER_SECS = 30.0        # how long a spoken "yes" still accepts an offer
WHATS_NEXT = "What's next?"  # the follow-up when they said they had a few things and one is done
_NUMBERS = {3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}


def slow_line(goal: str | None) -> str:
    """The line for a slow step, about the goal: the last milestone, "Getting your inbox" ->
    "Still getting your inbox…". Without one, "Still on it."."""
    from saarthi.intents import progressive
    g = progressive(" ".join((goal or "").split()).rstrip(".!…"))
    first = g.split(" ", 1)[0]
    if not first.lower().endswith("ing") or len(g) > 60:
        return STILL_LINE
    return "Still " + g[0].lower() + g[1:] + "…"


def via_place(via: str) -> str:
    """Where the person is: "phone" (away from the Mac, can't see it) or "mac"."""
    return "phone" if (via or "").startswith("phone") else "mac"


def pick_followup(summary: dict, mode: str, busy: bool) -> dict | None:
    """The follow-up to say after a task, or None. {"text", "task", "offer"}.
    One at most per task, from done's followup (no extra model call). None when the setting is
    off, for facts when it's "offers", for rules and recipes (they have no AI; the one exception
    is "What's next?" after "a few things"), and when the person is busy (another task asked
    within BUSY_SECS)."""
    text = " ".join(str(summary.get("followup") or "").split())
    if not text or summary.get("outcome") != "finished":
        return None
    if summary.get("clarify"):  # "Exit full screen in Chrome?": the result itself, whatever the setting
        return {"text": text, "task": summary.get("followup_task") or None, "offer": True}
    if mode == "off" or busy:
        return None
    route = summary.get("route") or ""
    if route == "recipe" or (route == "rules" and text != WHATS_NEXT):
        return None
    offer = text.endswith("?")
    if mode == "offers" and not offer:
        return None
    task = summary.get("followup_task") if offer else None
    return {"text": text, "task": task or None, "offer": offer}


def _sentence(text: str, limit: int = 160) -> str:
    s = " ".join((text or "").split())
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s if not s or s[-1] in ".!?…" else s + "."


def screen_milestone(io, text: str) -> None:
    """The screen route's own words between actions ("Opening the File menu"): shown in the
    steps (tell kind "note"), never said. They're about clicks, not about the goal."""
    from saarthi.voice import first_sentence
    line = first_sentence(text, 100)
    if line and hasattr(io, "tell"):
        io.tell(line, "note")


def rest_of_answer(answer: str, said: set[int]) -> str:
    """The final line when some findings were already said aloud: only what's new. Finding i
    stands for answer item i (the planner reports them in the answer's order)."""
    items = [ln for ln in (answer or "").splitlines() if _BULLET.match(ln)]
    if not items:
        return "That's everything; the full answer is on screen."
    n = len(items)
    rest = [it for i, it in enumerate(items) if i not in said]
    if not rest:
        head = "That's it" if n == 1 else "That's both" if n == 2 else f"That's all {_NUMBERS.get(n, n)}"
        return f"{head}; the full text is on screen."
    spoken = spoken_answer("\n".join(rest))
    tail = "" if spoken.endswith("on screen.") else " The full text is on screen."
    return f"And {'one' if len(rest) == 1 else len(rest)} more: {spoken}{tail}"


def said_indices(findings: list[str], said: list[str]) -> set[int]:
    """Which findings (by position) were said aloud."""
    left = list(said)
    out = set()
    for i, f in enumerate(findings):
        if f in left:
            left.remove(f)
            out.add(i)
    return out or set(range(len(said)))  # findings unknown (an old event): assume the first ones


def final_line(ev: dict, said: list[str]) -> tuple[str, bool]:
    """(text, important) for a task_end event. Empty text: say nothing (the person stopped it).
    ev["findings"]: every finding of the task, in order; `said`: the ones said aloud."""
    s = ev.get("summary") or {}
    outcome = s.get("outcome") or ""
    if not outcome or outcome in ("stopped", "aborted", "rejected"):
        return "", False
    if outcome not in ("finished", "dry-run"):
        text = ev.get("spoken") or " ".join(x for x in (ev.get("problem"), ev.get("fix")) if x)
        return text, True
    answer = (s.get("answer") or "").strip()
    if answer:
        if said:
            return rest_of_answer(answer, said_indices(ev.get("findings") or [], said)), True
        return ev.get("spoken_answer") or spoken_answer(answer), True
    if s.get("actions") == 0 and (s.get("model_calls") or 0) > 0:  # a reply ("hey"): all of it
        return (s.get("final_text") or "")[:240], True
    # A visible task: the screen is the answer for someone at the Mac who typed it. Say it when
    # they asked by voice, are on the phone, or it took long enough that they looked away.
    via = ev.get("via") or "typed"
    important = ((s.get("wall_secs") or 0) > LONG_RESULT_SECS or via in VOICE_VIAS
                 or via_place(via) == "phone")
    return ev.get("spoken") or "", important


class Narrator:
    """Listens to the bus (EventBus.listen) and publishes "tell", "say" and "say_clear" events.
    tick() does the time-based part; a thread calls it while a task runs (watch=False in tests,
    which call tick themselves with a fake clock)."""

    def __init__(self, bus, clock=time.time, level: str = DEFAULT_LEVEL, watch: bool = True,
                 rng: random.Random | None = None):
        self.bus, self.clock = bus, clock
        self.level = level if level in LEVELS else DEFAULT_LEVEL
        self.followups = DEFAULT_FOLLOWUPS
        self.rng = rng or random.Random()
        self._last_ack = ""
        self._quiet: dict[str, float | None] = {}   # why we're silent -> until when (None: until told)
        self.t: dict | None = None                   # the running task
        self._lock = threading.RLock()
        self._watch = watch
        self._thread: threading.Thread | None = None
        bus.listen(self.on_event)

    # ---- settings and silence (from the front ends) ---------------------------------------- #

    def set_level(self, level: str) -> bool:
        with self._lock:
            if level not in LEVELS:
                return False
            if level != self.level:
                self.level = level
                self.bus.publish("talk", level=level, followups=self.followups)
            return True

    def set_followups(self, mode: str) -> bool:
        with self._lock:
            if mode not in FOLLOWUP_MODES:
                return False
            if mode != self.followups:
                self.followups = mode
                self.bus.publish("talk", level=self.level, followups=mode)
            return True

    def quiet(self, reason: str, on: bool) -> None:
        """reason: "talking" (the person speaks: live voice activity, or the push-to-talk mic is
        open) or "mic_busy" (another app is using the microphone). While any is on, nothing is
        said; lines still show."""
        with self._lock:
            now = self.clock()
            was = self.hushed(now)
            if on:
                self._quiet[reason] = now + TALKING_MAX_SECS if reason == "talking" else None
            else:
                self._quiet.pop(reason, None)
            if on and not was:
                self.clear()

    def hushed(self, now: float | None = None) -> bool:
        with self._lock:
            now = self.clock() if now is None else now
            for r, until in list(self._quiet.items()):
                if until is not None and now >= until:
                    del self._quiet[r]
            return bool(self._quiet)

    def clear(self) -> None:
        """Drop the line waiting to be said, and tell the front ends to stop talking."""
        with self._lock:
            if self.t is not None:
                self.t["pending"] = None
            self.bus.publish("say_clear")

    def command(self, body: dict) -> dict:
        """What a front end tells the narrator (the bridge's "narrator" command, the phone's POST
        /api/narrator): the talk level ("chatty" | "normal" | "quiet"), follow-ups ("on" |
        "offers" | "off"), "talking" (the person speaks: say nothing now), "mic_busy" (another app
        uses the Mac's microphone), "clear" (Esc: drop what's waiting and stop talking)."""
        if "level" in body and not self.set_level(str(body["level"])):
            return {"ok": False, "error": f"unknown talk level {body['level']!r}"}
        if "followups" in body and not self.set_followups(str(body["followups"])):
            return {"ok": False, "error": f"unknown follow-ups setting {body['followups']!r}"}
        for reason in ("talking", "mic_busy"):
            if reason in body:
                self.quiet(reason, bool(body[reason]))
        if body.get("clear"):
            self.clear()
        return {"ok": True, **self.state()}

    def said_findings(self) -> list[str]:
        with self._lock:
            return list(self.t["said_findings"]) if self.t else []

    def findings(self) -> list[str]:
        with self._lock:
            return list(self.t["findings"]) if self.t else []

    def state(self) -> dict:
        with self._lock:
            return {"level": self.level, "followups": self.followups, "quiet": sorted(self._quiet)}

    # ---- engine events ---------------------------------------------------------------------- #

    def on_event(self, ev: dict) -> None:
        t = ev.get("type")
        if t not in ("task_start", "step", "tell", "confirm", "task_end"):
            return
        with self._lock:
            now = self.clock()
            if t == "task_start":
                self._start(ev, now)
                return
            if self.t is None:
                return
            if t == "step":
                self._step(ev, now)
            elif t == "tell" and ev.get("kind") in ("milestone", "finding"):
                text = _sentence(ev.get("text") or "")
                if not text:
                    return
                if ev["kind"] == "finding":
                    self.t["findings"].append(text)
                elif mentions_mechanics(text, self.t["task"], self.t["places"]):
                    return  # "Opening Gmail in Chrome": shown in the steps, not said
                else:
                    self.t["goal"] = text
                self._offer(ev["kind"], text, now)
            elif t == "confirm":
                self.t["pending"] = None  # whatever was waiting is out of date now
                if not self.hushed(now):
                    self._say("approval", ev.get("spoken") or ev.get("intent") or "Allow this step?", now)
            elif t == "task_end":
                ev.setdefault("findings", list(self.t["findings"]))
                text, important = final_line(ev, ev.get("said_findings") or self.t["said_findings"])
                if text and not self.hushed(now):
                    self._say("final", text, now, important=important)
                f = ev.get("followup")
                if isinstance(f, dict) and f.get("text") and not self.hushed(now):
                    self._say("followup", f["text"], now, important=important, offer=bool(f.get("offer")))
                self.t = None

    def _start(self, ev: dict, now: float) -> None:
        via = ev.get("via") or "typed"
        self.t = {"start": now, "via": via, "last": None, "pending": None, "findings": [], "said_findings": [],
                  "steps": {}, "long": False, "long_shown": False, "task": ev.get("task") or "",
                  "places": set(), "goal": "", "slow_said": False}
        # A task that ends in about a second (a rule, a recipe): the result line is the answer.
        if not self.hushed(now) and not ev.get("quick"):
            text = self._ack() if via in VOICE_VIAS and self.level != "quiet" else ""
            self.bus.publish("say", kind="ack", text=text, via=via, important=True)  # not counted as a line
        if self._watch and (self._thread is None or not self._thread.is_alive()):
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def _step(self, ev: dict, now: float) -> None:
        n = ev.get("n")
        steps = self.t["steps"]
        if ev.get("state") != "run":
            steps.pop(n, None)
            return
        if n in steps:
            return
        # a step that is slow by nature (the whole screen route) never gets a slow line
        steps[n] = {"at": now, "app": ev.get("app"), "slow": bool(ev.get("long_step"))}
        if ev.get("app"):
            self.t["places"].add(ev["app"])
        # The step itself ("Opening … in Google Chrome") is never said: it's how, not what.

    def _ack(self) -> str:
        """"Sure." / "On it." / "Okay.", not the same one twice in a row."""
        choices = [a for a in ACK_LINES if a != self._last_ack] or list(ACK_LINES)
        self._last_ack = self.rng.choice(choices)
        return self._last_ack

    def _timing(self) -> str:
        """The talk level whose gap and grace apply: chatty's for a phone task at "normal"."""
        if self.level == "normal" and self.t is not None and via_place(self.t["via"]) == "phone":
            return "chatty"
        return self.level

    def _offer(self, kind: str, text: str, now: float) -> None:
        """A line that may be said: wait for its turn, replace an older one, or drop it."""
        if self.hushed(now) or (self.level == "quiet"):
            return  # visual only; an unsaid finding is said at the end instead
        p = self.t["pending"]
        if p is not None and _RANK[p["kind"]] > _RANK[kind]:
            return
        self.t["pending"] = {"kind": kind, "text": text, "at": now}
        self._flush(now)

    def _flush(self, now: float) -> None:
        p = self.t["pending"]
        if p is None:
            return
        if self.hushed(now):
            self.t["pending"] = None
            return
        last = self.t["last"]
        since = float("inf") if last is None else now - last
        if p["kind"] == "finding":
            ready = since >= FINDING_GAP
        elif p["kind"] == "slow":
            ready = since >= GAP.get(self._timing(), 0)
        else:
            if now - p["at"] > STALE_SECS:
                self.t["pending"] = None
                return
            level = self._timing()
            ready = now - self.t["start"] >= GRACE.get(level, 0) and since >= GAP.get(level, 0)
        if ready:
            self.t["pending"] = None
            self._say(p["kind"], p["text"], now)

    def _say(self, kind: str, text: str, now: float, important: bool = True, **extra) -> None:
        self.t["last"] = now
        if kind == "finding":
            self.t["said_findings"].append(text)
        self.bus.publish("say", kind=kind, text=text, via=self.t["via"], important=important, **extra)

    # ---- time -------------------------------------------------------------------------------- #

    def tick(self, now: float | None = None) -> None:
        with self._lock:
            if self.t is None:
                return
            now = self.clock() if now is None else now
            t = self.t
            for s in t["steps"].values():
                if not s["slow"] and now - s["at"] >= SLOW_STEP_SECS:
                    s["slow"] = True
                    if t["slow_said"]:
                        continue  # once per task: the second time it's news to nobody
                    t["slow_said"] = True
                    line = slow_line(t["goal"])
                    self.bus.publish("tell", kind="slow", text=line)
                    self._offer("slow", line, now)
            self._flush(now)  # a waiting finding goes before the long-task line
            elapsed = now - t["start"]
            if not t["long_shown"] and elapsed >= LONG_TASK_SECS:
                t["long_shown"] = True
                self.bus.publish("tell", kind="long", text=LONG_LINE)
            if not t["long"] and elapsed >= LONG_TASK_SECS:
                if self.level == "quiet" or elapsed >= LONG_GIVE_UP_SECS or self.hushed(now):
                    t["long"] = True  # held back is out of date: never said later
                elif t["pending"] is not None and t["pending"]["kind"] == "finding":
                    pass  # after the finding
                elif not self.hushed(now) and (t["last"] is None or now - t["last"] >= FINDING_GAP):
                    t["long"] = True
                    if t["pending"] is not None and t["pending"]["kind"] != "finding":
                        t["pending"] = None
                    self._say("long", LONG_LINE, now)
            self._flush(now)

    def _loop(self) -> None:
        while True:
            time.sleep(0.25)
            with self._lock:
                if self.t is None:
                    self._thread = None
                    return
            self.tick()
