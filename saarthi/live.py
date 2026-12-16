"""Live voice: a conversation with Saarthi over OpenAI's Realtime API, on the Mac or the phone.

The voice model only talks. Saarthi's own engine does the work: the model has four small
tools, and each one lands on the same Runner that the Run button, push to talk and the phone
use. This module holds everything both front ends must agree on, so the rules live in one
tested place:

- the model's instructions and tools (session_config): the Mac sends them in session.update,
  the phone gets them baked into its short-lived client key (mint_client_secret)
- what each tool call does (run_task, stop_task, answer_approval, status). A spoken answer
  never approves a risky step (RemoteIO.try_answer refuses "via": "voice"). A task may lean on
  the conversation ("reply to the second one"): the engine keeps the same short-term
  conversation for every device (conversation.py) and resolves it. The call starts with that
  conversation in its instructions, so the voice model and the engine know the same recent tasks.
- what the engine tells the model while a call is live (note_for): task_start, important log
  lines, approval questions, the narrator's lines while a task runs (milestones, findings, a slow
  step, the long-task line: narrator.py decides when), task_end with the answer and the findings
  already said. LiveHub publishes them on the event bus as "live_note" events; the live front
  end adds them to its conversation.
- one live call at a time across the Mac and the phone (LiveHub.start ends the other one)
- minutes and cost per call and per day, and the daily cap (runs/live_usage.jsonl: numbers
  only, never audio or words)

Models and prices: https://developers.openai.com/api/docs/pricing (checked Dec 2026).
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import date
from pathlib import Path

DEFAULT_MODEL = "gpt-realtime-2.1-mini"
BETTER_MODEL = "gpt-realtime-2.1"
MODELS = (DEFAULT_MODEL, BETTER_MODEL)
VOICES = ("marin", "cedar", "coral", "sage", "shimmer", "ballad", "alloy", "ash", "echo", "verse")
DEFAULT_VOICE = "marin"  # OpenAI recommends marin and cedar for quality; marin is warm and natural
DEFAULT_CAP_MINUTES = 30
SILENCE_HANGUP_SECS = 60    # the front ends hang up after this long with nobody talking and no task
STALE_SECS = 90             # a front end that stopped sending heartbeats has gone away
TRANSCRIBE_MODEL = "gpt-transcribe"  # the person's words, for the on-screen transcript
KEY_TTL_SECS = 60           # the phone's client key: long enough to open one call

# US dollars per 1M tokens: audio in, cached audio in, audio out, text in, cached text in, text out.
PRICES = {
    "gpt-realtime-2.1-mini": dict(audio_in=10.0, audio_cached=0.30, audio_out=20.0,
                                  text_in=0.60, text_cached=0.06, text_out=2.40),
    "gpt-realtime-2.1": dict(audio_in=32.0, audio_cached=0.40, audio_out=64.0,
                             text_in=4.0, text_cached=0.40, text_out=24.0),
}
TRANSCRIBE_PER_MINUTE = 0.0045  # gpt-transcribe


def cost(model: str, usage: dict | None) -> float:
    """US dollars for one Realtime response, from its usage (response.done)."""
    if not usage:
        return 0.0
    p = PRICES.get(model) or PRICES[DEFAULT_MODEL]
    inp = usage.get("input_token_details") or {}
    out = usage.get("output_token_details") or {}
    cached = inp.get("cached_tokens_details") or {}
    a_cached, t_cached = cached.get("audio_tokens") or 0, cached.get("text_tokens") or 0
    a_in = max(0, (inp.get("audio_tokens") or 0) - a_cached)
    t_in = max(0, (inp.get("text_tokens") or 0) - t_cached)
    if not inp and usage.get("input_tokens"):  # no breakdown: count it all as text
        t_in = usage["input_tokens"]
    usd = (a_in * p["audio_in"] + a_cached * p["audio_cached"] + t_in * p["text_in"] + t_cached * p["text_cached"]
           + (out.get("audio_tokens") or 0) * p["audio_out"] + (out.get("text_tokens") or 0) * p["text_out"])
    if not out and usage.get("output_tokens"):
        usd += usage["output_tokens"] * p["audio_out"]  # unknown split: assume audio (the dearer one)
    return usd / 1_000_000


def transcription_cost(usage: dict | None) -> float:
    """The person's words, transcribed for the screen (input_audio_transcription.completed)."""
    if not usage:
        return 0.0
    if usage.get("type") == "duration":
        return (usage.get("seconds") or 0) / 60 * TRANSCRIBE_PER_MINUTE
    return 0.0  # token-billed transcription models aren't used here


# ---- what the voice model is told -------------------------------------------------------------- #

INSTRUCTIONS = """You are Saarthi, a helpful guide who runs this person's Mac for them. You talk; Saarthi's engine does the work through your tools. You are on a live voice call.

How you sound
- Short and warm: one or two sentences. No filler, no "great question", no repeating what they said.
- Reply in the language they used: English, Hindi, or Hinglish (the two mixed). Keep names of people, files, apps and websites exactly as they said them: never translate or respell them.

Doing things
- When they ask for something on the Mac, say a two- or three-word acknowledgement ("On it." / "Ho jayega.") and call run_task in the same turn.
- The engine remembers the last few tasks and their results (from this call, the Mac and the phone) and resolves "that one", "the second email", "uska reply", "again", "a little more". When you know exactly what they mean, write it out with exact names, subjects, senders and apps: after a list of emails, "reply to the second one saying I'll be there" becomes run_task("Reply to the email from Priya Shah with subject 'Dinner on Friday', saying: I'll be there."). When you aren't sure, pass their words as they said them ("reply to the second one saying I'll be there"); the engine works it out or asks. Don't ask them to repeat what's in the conversation.
- "New conversation" / "forget that" / "start over": call run_task with their words; it clears the engine's memory of earlier tasks. Then forget those tasks yourself too.
- While a task runs, stay quiet, except when the engine sends a progress note or a finding: say it in a few words, in your own way ("Opening Gmail." / "Found three unread."; a finding in one short sentence), then stop. No filler, no guesses, nothing the note doesn't say. If they start talking or interrupt you, drop that line for good: never go back to it.
- Never say something is done until a task-ended note says so. If it failed or stopped, say so plainly with the one-line reason, and the fix if there is one.
- Answers: say at most three short items, then "the rest is on screen". The full answer is already on their screen. Never repeat a finding you already said during the task: say only what's new, or "That's all three; the full text is on screen."

While a task runs
- "How's it going?" / "kya hua?": call status and say one line.
- A new request while one runs: don't start it. Ask: "I'm still on the first one. Stop it, or do this next?" If they say next: run_task with when="next". If they say stop it: stop_task, then run_task with when="next". Only one task can wait.
- If they correct the running task ("no wait, the other file"), ask one short question: "Stop this and use the other file?" Don't stop it on your own.

Stopping
- Being interrupted ("wait", "ruko", "ek second", "no no") only means stop talking and listen. It never stops a task.
- Call stop_task only when they clearly ask to stop or cancel the task ("stop", "cancel", "stop the task", "band karo", "cancel kar do").

Approvals
- When the engine asks for an approval, read the question aloud exactly as given, then ask "yes or no?".
- Safe ones: answer with answer_approval when they say yes or no.
- Risky ones: you can't approve them. Say: "This one needs a tap; it's on your {surface}." Don't call answer_approval for a risky one.
- If answer_approval is refused, say the same thing.

Notes in this conversation that start with "[engine]" come from Saarthi's engine, not from the person. Never read them out word for word; use them."""

TOOLS = [
    {
        "type": "function", "name": "run_task",
        "description": "Ask Saarthi's engine to do one thing on the Mac. Write it out with exact names, subjects, "
                       "files and apps when you know them; the engine also remembers the last few tasks and "
                       "resolves \"that one\", \"again\", \"a little more\" itself.",
        "parameters": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "One complete instruction, e.g. \"Find the PDF invoice "
                         "named 'GST Invoice Nov 2026' in Downloads and email it to Rahul Mehta in Mail.\""},
                "when": {"type": "string", "enum": ["now", "next"],
                         "description": "now (default): start it, refused while a task runs. next: run it after "
                                        "the current task (one can wait)."},
            },
            "required": ["task"],
        },
    },
    {
        "type": "function", "name": "stop_task",
        "description": "Stop the running task before its next step (and drop a waiting one). Only when the person "
                       "clearly asks to stop or cancel the task.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "type": "function", "name": "answer_approval",
        "description": "Answer the engine's approval question for a SAFE step. Risky steps are refused: they need a "
                       "tap on the screen.",
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "The approval id from the engine's note, e.g. confirm-3."},
                "approved": {"type": "boolean"},
                "reason": {"type": "string", "description": "Optional, when not approved: what to do instead. "
                           "Empty means stop the task."},
            },
            "required": ["id", "approved"],
        },
    },
    {
        "type": "function", "name": "status",
        "description": "What the engine is doing right now: the task, how long it has run, the current step, an "
                       "approval waiting, a task waiting its turn.",
        "parameters": {"type": "object", "properties": {}},
    },
]


def surface_of(owner: str) -> str:
    return "phone" if (owner or "").startswith("phone") else "screen"


def instructions(owner: str) -> str:
    return INSTRUCTIONS.replace("{surface}", surface_of(owner))


CONTEXT_CHARS = 3000   # the conversation in a call's instructions: about 750 text tokens, cached after the first turn


def session_config(model: str = DEFAULT_MODEL, voice: str = DEFAULT_VOICE, owner: str = "mac",
                   keywords: list[str] | None = None, context: str = "") -> dict:
    """The Realtime session (GA shape): what the Mac sends in session.update and what the phone's
    client key is minted with. Audio is 24 kHz 16-bit mono PCM on the Mac; WebRTC ignores the format.
    context: the engine's conversation so far (conversation.Conversation.block), so the voice
    model knows the tasks done before the call, on any device."""
    from saarthi.voice import LANGUAGES, PROMPT, clean_keywords
    transcription: dict = {"model": TRANSCRIBE_MODEL, "languages": LANGUAGES, "prompt": PROMPT}
    words = clean_keywords(keywords or [])
    if words:
        transcription["keywords"] = words
    return {
        "type": "realtime",
        "model": model if model in MODELS else DEFAULT_MODEL,
        "instructions": instructions(owner) + (
            "\n\nBefore this call (the engine's memory; the person may refer to it):\n" + context if context else ""),
        "output_modalities": ["audio"],
        "audio": {
            "input": {
                "format": {"type": "audio/pcm", "rate": 24000},
                "transcription": transcription,
                "noise_reduction": {"type": "near_field" if owner == "mac" else "far_field"},
                # Fast turns: about half a second of quiet ends a turn. Speaking over the model
                # cancels its reply (barge-in); it never touches a running task.
                "turn_detection": {"type": "server_vad", "threshold": 0.55, "prefix_padding_ms": 300,
                                   "silence_duration_ms": 550, "create_response": True,
                                   "interrupt_response": True},
            },
            "output": {"format": {"type": "audio/pcm", "rate": 24000},
                       "voice": voice if voice in VOICES else DEFAULT_VOICE},
        },
        "tools": TOOLS,
        "tool_choice": "auto",
        "max_output_tokens": 1024,
    }


# ---- what the engine takes ------------------------------------------------------------------------- #

def task_problem(task: str) -> str | None:
    """Why a task can't go to the engine as it is, or None. A follow-up that leans on the
    conversation ("reply to that one") is fine: the engine resolves it (conversation.py)."""
    if not (task or "").strip():
        return "The task is empty."
    return None


# ---- the tools, on the engine's side --------------------------------------------------------------- #

def run_task(runner, task: str, opts: dict, when: str = "now") -> dict:
    """run_task(task, when). Starts the task, keeps it for later (when="next", or while a Stop is
    taking effect), or says what is in the way."""
    problem = task_problem(task)
    if problem:
        return {"ok": False, "error": problem}
    if runner.running and (when == "next" or runner.stopping):
        err = runner.enqueue(task, opts)
        if err:
            return {"ok": False, "error": f"Not queued: {err}. Only one task can wait."}
        return {"ok": True, "queued": True, "running_task": runner.task,
                "say": "Okay, I'll do that next."}
    if runner.running:
        return {"ok": False, "busy": True, "running_task": runner.task,
                "say": "I'm still on the first one. Stop it, or do this next?"}
    err = runner.start(task, opts)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "started": True}


def stop_task(runner) -> dict:
    if runner.stop():
        return {"ok": True, "stopping": True, "say": "Stopping."}
    return {"ok": False, "error": "Nothing is running."}


def answer_result(err: str | None, approved: bool, owner: str) -> dict:
    """The tool's answer for answer_approval, from RemoteIO.try_answer's error (None = taken)."""
    from saarthi.voice import VOICE_REFUSED
    if err is None:
        return {"ok": True, "approved": approved}
    if err == VOICE_REFUSED:
        return {"ok": False, "refused": True, "error": err,
                "say": f"This one needs a tap; it's on your {surface_of(owner)}."}
    return {"ok": False, "error": err}


def answer_approval(runner, pending: str, approved: bool, reason: str = "", owner: str = "mac") -> dict:
    payload = {"approved": bool(approved), "via": "voice"}
    if not approved and reason:
        payload["reason"] = reason
    return answer_result(runner.try_answer(str(pending or ""), payload), bool(approved), owner)


def status(runner, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    io = runner.io if runner.running else None
    out: dict = {"running": runner.running}
    if runner.running:
        out["task"] = runner.task
        if runner.started_at:
            out["seconds"] = round(now - runner.started_at)
        if io is not None and getattr(io, "last_step", ""):
            out["step"] = io.last_step
        if runner.stopping:
            out["stopping"] = True
        ask = runner.open_confirm()
        if ask:
            out["approval"] = {"id": ask["pending"], "question": ask["intent"], "risky": bool(ask["risk"])}
    if runner.queued:
        out["waiting"] = runner.queued[0]
    return out


# ---- what the engine tells the model ---------------------------------------------------------------- #

_IMPORTANT_LOG = re.compile(r"^(Error|\[mac\] the screen is locked|The waiting task didn't start)", re.I)
MAX_ANSWER_CHARS = 2500


def note_for(ev: dict, owner: str = "mac") -> dict | None:
    """An engine event as a note for the voice model: {"text", "respond"}, or None for events it
    doesn't need. respond: the model should say something now."""
    t = ev.get("type")
    if t == "task_start":
        return {"text": f"[engine] Task started: {ev.get('task', '')}", "respond": False}
    if t == "resolved" and ev.get("text"):
        return {"text": f"[engine] The engine took that to mean: {ev['text']}", "respond": False}
    if t == "conversation" and ev.get("reason") not in (None, "turn"):
        return {"text": "[engine] The conversation was cleared (a new conversation, or a long pause): forget earlier "
                        "tasks and results, and don't refer to them.", "respond": False}
    if t == "confirm":
        intent = ev.get("intent") or "Allow this step?"
        if ev.get("risk"):
            text = (f"[engine] Approval needed, id {ev.get('pending')}: \"{intent}\" It is RISKY ({ev['risk']}): "
                    f"voice can't approve it. Read the question aloud, then say: \"This one needs a tap; it's on "
                    f"your {surface_of(owner)}.\"")
        else:
            text = (f"[engine] Approval needed, id {ev.get('pending')}: \"{intent}\" It is a safe step: read the "
                    "question aloud and ask yes or no, then call answer_approval.")
        return {"text": text, "respond": True}
    if t == "answered" and ev.get("result") == "timeout":
        return {"text": "[engine] No answer to the approval in time, so that step was not run.", "respond": False}
    if t == "log" and _IMPORTANT_LOG.match(ev.get("text") or ""):
        return {"text": f"[engine] {ev['text'][:300]}", "respond": False}
    if t == "say":
        return _say_note(ev)
    if t == "task_end":
        s = ev.get("summary") or {}
        parts = [f"[engine] Task ended ({s.get('outcome') or 'unknown'}): {ev.get('task', '')}"]
        if ev.get("spoken"):
            parts.append(f"Result: {ev['spoken']}")
        if ev.get("problem"):
            parts.append(f"Problem: {ev['problem']}" + (f" Fix: {ev['fix']}" if ev.get("fix") else ""))
        answer = (s.get("answer") or "").strip()
        said = ev.get("said_findings") or []
        if answer:
            if len(answer) > MAX_ANSWER_CHARS:
                answer = answer[:MAX_ANSWER_CHARS] + " …(more on screen)"
            parts.append(f"Answer (the full text is on their screen; keep it for follow-ups):\n{answer}")
            if said:
                from saarthi.narrator import final_line
                parts.append("You already said these during the task: " + " | ".join(said) + "\nDon't repeat "
                             f"them. Say only what's new, in one or two short sentences, e.g. \"{final_line(ev, said)[0]}\"")
            else:
                parts.append("Say at most three short items, then 'the rest is on screen'.")
        else:
            parts.append("Tell them the result in one sentence, about what they wanted, not the app or the clicks.")
        f = ev.get("followup")
        if isinstance(f, dict) and f.get("text"):
            if f.get("task"):
                parts.append(f"Then, after a short pause, offer: \"{f['text']}\" If they say yes, call run_task "
                             f"with: \"{f['task']}\". If they say no or talk about something else, drop it.")
            elif f.get("offer"):
                parts.append(f"Then, after a short pause, ask: \"{f['text']}\" and wait for their next task.")
            else:
                parts.append(f"Then, after a short pause, add: \"{f['text']}\"")
        return {"text": "\n".join(parts), "respond": True}
    return None


def _say_note(ev: dict) -> dict | None:
    """The narrator's lines (narrator.py), for the voice model to say in its own words. It has
    already decided when: the gap, the person talking, the talk level. The acknowledgement and
    the approval and final lines are the model's own (task_start, confirm and task_end notes)."""
    kind, text = ev.get("kind"), (ev.get("text") or "").strip()
    if not text:
        return None
    if kind == "finding":
        return {"text": f"[engine] Part of the answer, found just now: \"{text}\" Say it in one short sentence, "
                        "then stop. At the end, don't repeat it.", "respond": True}
    if kind in ("milestone", "slow", "long"):
        return {"text": f"[engine] Progress, for right now: \"{text}\" Say it in a few words, in your own way, "
                        "then stop. If you get interrupted, drop it.", "respond": True}
    return None


# ---- one live call at a time, minutes and cost ----------------------------------------------------- #

class LiveHub:
    """The live call on this Mac (from the Mac app or the phone), at most one.

    Publishes on the event bus, which reaches the Mac app (through the bridge) and the phone
    (server-sent events):
      {"type": "live", "on": true, "call", "owner"}            a call started
      {"type": "live", "on": false, "call", "reason", ...}     a call ended: hangup, moved (another
                                                              device started one), cap, lost
      {"type": "live_note", "call", "text", "respond", "hangup"?}   for the voice model (note_for)
    """

    def __init__(self, bus, runner, runs_dir: Path, model: str = DEFAULT_MODEL, voice: str = DEFAULT_VOICE,
                 cap_minutes: float = DEFAULT_CAP_MINUTES, clock=time.time, watch: bool = True):
        self.bus, self.runner, self.runs_dir = bus, runner, Path(runs_dir)
        self.model, self.voice, self.cap_minutes = model, voice, cap_minutes
        self.keywords: list[str] = []
        self.clock = clock
        self.call: dict | None = None
        self._lock = threading.RLock()
        self._watch = watch
        self._thread: threading.Thread | None = None

    # ---- settings (the Mac app's choices; the phone uses the same) ---- #

    def configure(self, model: str | None = None, voice: str | None = None, cap_minutes: float | None = None,
                  keywords: list[str] | None = None) -> None:
        with self._lock:
            if model in MODELS:
                self.model = model
            if voice in VOICES:
                self.voice = voice
            if cap_minutes is not None and cap_minutes > 0:
                self.cap_minutes = float(cap_minutes)
            if keywords is not None:
                self.keywords = list(keywords)

    def session(self, owner: str) -> dict:
        conv = getattr(self.runner, "conversation", None)
        context = conv.block(CONTEXT_CHARS) if conv is not None else ""
        return session_config(self.model, self.voice, owner, self.keywords, context)

    # ---- the call ---- #

    def start(self, owner: str) -> dict:
        """Start a call for owner ("mac" or "phone:<device>"). Ends one that is live elsewhere."""
        with self._lock:
            today = self.today()
            if today["minutes"] >= self.cap_minutes:
                return {"ok": False, "cap_reached": True, "today": today,
                        "error": f"Today's {self.cap_minutes:g} minutes of live talk are used up. Push to talk still "
                                 "works; the limit is in Settings > Live."}
            if self.call is not None:
                self._end_locked("moved", to=owner)
            now = self.clock()
            self.call = {"id": secrets.token_hex(6), "owner": owner, "started": now, "beat": now,
                         "model": self.model, "voice": self.voice, "cost": 0.0, "responses": 0,
                         "cap_said": None}
            call = self.call
            self.bus.publish("live", on=True, call=call["id"], owner=owner, model=call["model"], voice=call["voice"])
            if self._watch and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(target=self._watch_loop, daemon=True)
                self._thread.start()
            return {"ok": True, "call": call["id"], "model": call["model"], "voice": call["voice"],
                    "session": self.session(owner), "cap_minutes": self.cap_minutes, "today": today}

    def usage(self, call_id: str, usage: dict | None = None, transcription: dict | None = None) -> dict:
        """A response's usage (response.done) or a transcription's, or just a heartbeat (both None).
        Returns the running totals and whether the daily cap is reached."""
        with self._lock:
            c = self.call
            if c is None or c["id"] != call_id:
                return {"ok": False, "ended": True, "error": "This live call has ended."}
            c["beat"] = self.clock()
            if usage:
                c["cost"] += cost(c["model"], usage)
                c["responses"] += 1
            if transcription:
                c["cost"] += transcription_cost(transcription)
            return {"ok": True, **self.totals()}

    def end(self, call_id: str | None = None, reason: str = "hangup") -> dict:
        with self._lock:
            if self.call is None or (call_id and self.call["id"] != call_id):
                return {"ok": False, "error": "No such live call."}
            return {"ok": True, **self._end_locked(reason)}

    def totals(self) -> dict:
        with self._lock:
            today = self.today()
            c = self.call
            out = {"today_minutes": round(today["minutes"], 2), "today_cost": round(today["cost"], 4),
                   "cap_minutes": self.cap_minutes, "cap_reached": today["minutes"] >= self.cap_minutes}
            if c is not None:
                out.update(call_minutes=round((self.clock() - c["started"]) / 60, 2), call_cost=round(c["cost"], 4))
            return out

    def today(self) -> dict:
        """Minutes and cost of today's calls, including the live one."""
        mins, usd = 0.0, 0.0
        day = date.fromtimestamp(self.clock()).isoformat()
        try:
            for line in (self.runs_dir / "live_usage.jsonl").read_text().splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("date") == day:
                    mins += rec.get("seconds", 0) / 60
                    usd += rec.get("cost_usd", 0)
        except OSError:
            pass
        if self.call is not None:
            mins += (self.clock() - self.call["started"]) / 60
            usd += self.call["cost"]
        return {"minutes": mins, "cost": usd}

    def _end_locked(self, reason: str, **extra) -> dict:
        c, self.call = self.call, None
        if c is None:
            return {}
        secs = self.clock() - c["started"]
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "date": date.fromtimestamp(c["started"]).isoformat(),
               "owner": c["owner"].split(":")[0], "model": c["model"], "voice": c["voice"],
               "seconds": round(secs, 1), "cost_usd": round(c["cost"], 5), "responses": c["responses"],
               "reason": reason}
        try:
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            with (self.runs_dir / "live_usage.jsonl").open("a") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass
        self.bus.publish("live", on=False, call=c["id"], owner=c["owner"], reason=reason,
                         minutes=round(secs / 60, 2), cost=round(c["cost"], 4), **extra)
        return {"minutes": round(secs / 60, 2), "cost": round(c["cost"], 4)}

    # ---- engine events -> notes for the model; cap; a front end that went away ---- #

    def tick(self, events: list[dict] = ()) -> None:
        """One pass of the watcher: notes for new engine events, then the time-based checks."""
        with self._lock:
            c = self.call
            if c is None:
                return
            for ev in events:
                if ev.get("type") in ("live", "live_note"):
                    continue
                n = note_for(ev, c["owner"])
                if n:
                    self.bus.publish("live_note", call=c["id"], **n)
            now = self.clock()
            if c["cap_said"] is not None and now - c["cap_said"] > 30:
                self._end_locked("cap")  # the front end didn't hang up after its goodbye
                return
            if c["cap_said"] is None and self.today()["minutes"] >= self.cap_minutes:
                c["cap_said"] = now
                self.bus.publish("live_note", call=c["id"], respond=True, hangup="cap",
                                 text=f"[engine] Today's {self.cap_minutes:g} minutes of live talk are used up. Say a "
                                      "short goodbye in one sentence: push to talk still works. The call ends after.")
            if now - c["beat"] > STALE_SECS:
                self._end_locked("lost")

    def _watch_loop(self) -> None:
        last = self.bus.last_id
        while True:
            with self._lock:
                if self.call is None:
                    self._thread = None
                    return
            events = self.bus.since(last, timeout=1.0)
            if events:
                last = events[-1]["id"]
            self.tick(events)


def hub_from_env(bus, runner, runs_dir: Path) -> LiveHub:
    """`saarthi serve` without the Mac app: settings from SAARTHI_LIVE_MODEL / _VOICE / _CAP_MIN."""
    import os
    try:
        cap = float(os.environ.get("SAARTHI_LIVE_CAP_MIN") or DEFAULT_CAP_MINUTES)
    except ValueError:
        cap = DEFAULT_CAP_MINUTES
    hub = LiveHub(bus, runner, runs_dir)
    hub.configure(os.environ.get("SAARTHI_LIVE_MODEL"), os.environ.get("SAARTHI_LIVE_VOICE"), cap)
    return hub


# ---- the phone's short-lived key ------------------------------------------------------------------ #

def mint_client_secret(session: dict, client=None, ttl: int = KEY_TTL_SECS) -> dict:
    """A client key for one WebRTC call, minted with the real key, which stays on the Mac. The
    session (instructions, tools, voice) is fixed inside the key. Returns {"value", "expires_at"}."""
    if client is None:
        from openai import OpenAI

        from saarthi.errors import API_RETRIES
        client = OpenAI(timeout=20, max_retries=API_RETRIES)
    r = client.realtime.client_secrets.create(expires_after={"anchor": "created_at", "seconds": ttl},
                                              session=session)
    return {"value": r.value, "expires_at": r.expires_at}


TTS_MODEL = "gpt-4o-mini-tts"
TTS_PER_MINUTE = 0.015      # about: $12 per 1M audio tokens out (pricing page, Dec 2026); text in is negligible
MAX_TTS_CHARS = 1500


def speech(text: str, voice: str = DEFAULT_VOICE, client=None, timeout: float = 20) -> bytes:
    """Text as WAV (24 kHz, 16-bit mono) in one of the live voices: how the Mac app says replies
    outside a live call when its speaking voice is OpenAI. Raises on API errors."""
    if client is None:
        from openai import OpenAI
        client = OpenAI(timeout=timeout, max_retries=1)
    r = client.audio.speech.create(model=TTS_MODEL, voice=voice if voice in VOICES else DEFAULT_VOICE,
                                   input=(text or "")[:MAX_TTS_CHARS],
                                   instructions="Warm, natural and calm, like a helpful friend. Brief.",
                                   response_format="wav")
    return r.content if hasattr(r, "content") else r.read()


def wav_seconds(wav: bytes) -> float:
    """Length of a 24 kHz 16-bit mono WAV (the speech API's format)."""
    return max(0, len(wav) - 44) / (24000 * 2)


def preview_voice(voice: str, client=None) -> bytes:
    """A few seconds of the voice, as WAV, for the voice picker (OpenAI text-to-speech, the same voices)."""
    return speech("Namaste! I'm Saarthi. Tell me what you need, and I'll take care of it.", voice, client, timeout=30)
