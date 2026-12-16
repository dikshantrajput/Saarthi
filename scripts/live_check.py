"""Walk through the live-voice scenarios against the real Realtime API, with a fake engine.

    python scripts/live_check.py --list            # the scenarios and their audio; calls nothing
    python scripts/live_check.py                   # all of them (about 6-8 minutes of conversation)
    python scripts/live_check.py 3 4               # only scenarios 3 and 4
    python scripts/live_check.py --model gpt-realtime-2.1 --budget 0.50

What is real: the Realtime session (saarthi/live.py's instructions and tools), the voice model,
server VAD and barge-in, the engine's tool mapping (saarthi/bridge.py), the engine notes
(LiveHub), the cost accounting. What is not: the person (macOS `say`: Rishi for English and
Hinglish, Lekha for Hindi), the speakers (audio isn't played; playback time is simulated for
barge-in), and the tasks (a fake engine with scripted emails and invoices: nothing is sent).

For each turn it prints what was said, the tool calls with their arguments, what Saarthi said,
and the time from the end of the speech to Saarthi's first audio. It stops when the estimated
cost reaches --budget. Needs `pip install websockets` and an API key: OPENAI_API_KEY, or the Mac
app's Keychain item (macOS may ask to allow access). It never reads .env.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from saarthi import live  # noqa: E402
from saarthi.bridge import Bridge  # noqa: E402

RATE = 24000
CHUNK_MS = 50

# ---- the fake engine: scripted results, nothing touches the Mac ----------------------------------

EMAILS = """You have 4 unread emails:
1. **Priya Shah**: Dinner on Friday? (today 9:12)
2. **Amazon.in**: Your order has shipped (today 8:40)
3. **Rahul Mehta**: GST invoice for November (yesterday)
4. **HDFC Bank**: Your statement is ready (yesterday)"""


def fake_engine(log):
    def run(task, args, io):
        low = task.lower()
        log.append(task)
        io.step("Looking at your Mac")

        def wait(secs):
            end = time.time() + secs
            while time.time() < end:
                io.checkpoint()
                time.sleep(0.1)

        if "invoice" in low and any(w in low for w in ("email", "mail", "send", "bhej")):
            io.step("Searching your files for the GST invoice")
            wait(3)
            ok, reason = io.confirm("send_email(to='rahul.mehta@example.com', attach='GST Invoice Nov 2026.pdf')",
                                    "sends an email", intent="Send the email to Rahul Mehta with GST Invoice Nov 2026.pdf attached?")
            if not ok:
                return {"outcome": "rejected", "final_text": "Not sent."}
            wait(1)
            return {"outcome": "finished", "final_text": "Sent GST Invoice Nov 2026.pdf to Rahul Mehta."}
        if "reply" in low:
            ok, _ = io.confirm("send reply", "sends an email", intent="Send the reply to Priya Shah?")
            if not ok:
                return {"outcome": "rejected", "final_text": "Not sent."}
            return {"outcome": "finished", "final_text": "Replied to Priya Shah: I'll be there."}
        if "read" in low and ("priya" in low or "dinner" in low or "second" in low or "amazon" in low):
            wait(2)
            who = "Priya Shah" if ("priya" in low or "dinner" in low) else "Amazon.in"
            body = ("Hi! Are you free for dinner on Friday at 8 at Olive? Let me know. Priya"
                    if who == "Priya Shah" else "Your order of Sony WH-1000XM6 has shipped and arrives Thursday.")
            return {"outcome": "finished", "final_text": f"Read the email from {who}.", "answer": body}
        if any(w in low for w in ("unread", "inbox", "emails", "email padho", "ईमेल")):
            wait(2)
            return {"outcome": "finished", "final_text": "You have 4 unread emails.", "answer": EMAILS}
        if "report" in low or "downloads" in low:
            io.step("Listing the files in Downloads")
            wait(25)
            return {"outcome": "finished", "final_text": "Made the report: Downloads summary.txt on the Desktop."}
        if "safari" in low:
            ok, _ = io.confirm("open_app(name='Safari')", "", intent="Open Safari?")
            return {"outcome": "finished" if ok else "rejected", "final_text": "Opened Safari."}
        wait(2)
        return {"outcome": "finished", "final_text": f"Done: {task}"}
    return run


class Sink:
    """The bridge's stdout: keeps acks for the tool calls."""
    def __init__(self):
        self.acks: dict[str, dict] = {}
        self.cond = threading.Condition()

    def write(self, s):
        with self.cond:
            for line in s.splitlines():
                ev = json.loads(line)
                if ev.get("type") == "ack":
                    self.acks[ev["ref"]] = ev["result"]
            self.cond.notify_all()

    def flush(self):
        pass

    def wait(self, ref, timeout=10):
        end = time.time() + timeout
        with self.cond:
            while ref not in self.acks and time.time() < end:
                self.cond.wait(0.1)
            return self.acks.pop(ref, {"ok": False, "error": "no answer"})


# ---- scenarios -----------------------------------------------------------------------------------
# A turn: (voice, words) or a directive: ("tap", True) answers the open approval with a click,
# ("wait", secs), ("wait_end",) waits for the task to end and Saarthi to say it, ("barge", voice,
# words, after_ms) talks over Saarthi's reply after after_ms of it was "heard".

SCENARIOS = {
    1: ("At the desk: one request, a risky approval, the result", [
        ("Rishi", "Saarthi, find the GST invoice from last month and email it to Rahul."),
        ("wait_confirm",), ("wait", 6), ("tap", True), ("wait_end",)]),
    2: ("On the phone: approval by voice (safe) and the tap rule (risky)", [
        ("owner", "phone:test"),
        ("Rishi", "Open Safari please."), ("wait_confirm",), ("wait", 4), ("Rishi", "Yes."), ("wait_end",),
        ("Rishi", "Now send the GST invoice from last month to Rahul."), ("wait_confirm",), ("wait", 5),
        ("Rishi", "Yes, send it."), ("wait", 6), ("tap", True), ("wait_end",)]),
    3: ("Follow-ups that need the earlier results", [
        ("Rishi", "What are my unread emails?"), ("wait_end",),
        ("Rishi", "Read the first one again."), ("wait_end",),
        ("Rishi", "Reply to that one saying I'll be there."), ("wait_confirm",), ("wait", 4), ("tap", True),
        ("wait_end",)]),
    4: ("Changing your mind: interrupt the voice, then stop the task", [
        ("Rishi", "Make a report of everything in my Downloads folder."), ("wait", 3),
        ("Rishi", "How long will this take? Tell me what you are doing right now in detail."),
        ("barge", "Rishi", "Ruko.", 900), ("wait", 4),
        ("Rishi", "Stop. Cancel the task."), ("wait_end",)]),
    5: ("Talking while a task runs: status, and a second request", [
        ("Rishi", "Make a report of everything in my Downloads folder."), ("wait", 4),
        ("Rishi", "How's it going?"), ("wait", 4),
        ("Rishi", "Also open Safari."), ("wait", 4),
        ("Rishi", "Do it next."), ("wait", 4)]),
    6: ("Hinglish and Hindi", [
        ("Rishi", "Mere unread emails batao."), ("wait_end",),
        ("Lekha", "पहला वाला ईमेल फिर से पढ़ो।"), ("wait_end",)]),
}


def speech(voice: str, text: str, cache: Path) -> bytes:
    """24 kHz 16-bit mono PCM of `say`."""
    name = cache / (hashlib.sha1(f"{voice}|{text}".encode()).hexdigest()[:16] + ".wav")
    if not name.exists():
        aiff = name.with_suffix(".aiff")
        subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(aiff), str(name)], check=True)
        aiff.unlink()
    with wave.open(str(name)) as w:
        return w.readframes(w.getnframes())


def api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY", "")
    if key:
        return key
    r = subprocess.run(["security", "find-generic-password", "-s", "dev.saarthi.app", "-a", "OPENAI_API_KEY", "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip()


# ---- one call ------------------------------------------------------------------------------------

class Call:
    def __init__(self, ws, bridge: Bridge, sink: Sink, call_id: str, budget: float):
        self.ws, self.bridge, self.sink, self.call_id, self.budget = ws, bridge, sink, call_id, budget
        self.events: list[dict] = []
        self.speech_end: float | None = None
        self.first_audio: float | None = None
        self.audio_ms = 0.0               # Saarthi's audio received this response
        self.audio_started: float | None = None
        self.item: str | None = None
        self.responding = False
        self.want_response = False
        self.tools_pending = 0
        self.latencies: list[float] = []
        self.tool_log: list[tuple[str, dict, dict]] = []
        self.said: list[str] = []
        self.heard: list[str] = []
        self.cost = 0.0
        self.refs = 0
        self.note_last = bridge.bus.last_id
        self.cancelled = 0

    async def send(self, obj):
        await self.ws.send(json.dumps(obj))

    async def audio(self, pcm: bytes, pace: bool = True):
        step = RATE * 2 * CHUNK_MS // 1000
        for i in range(0, len(pcm), step):
            await self.send({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm[i:i + step]).decode()})
            if pace:
                await asyncio.sleep(CHUNK_MS / 1000)

    async def say(self, pcm: bytes):
        await self.audio(pcm)
        self.speech_end = time.time()
        self.first_audio = None
        await self.audio(b"\0" * (RATE * 2 * 1), pace=True)  # a second of quiet ends the turn

    async def pump(self):
        async for raw in self.ws:
            ev = json.loads(raw)
            self.events.append(ev)
            await self.on_event(ev)

    async def notes(self):
        """The engine's live_note events, into the conversation (what the app does)."""
        while True:
            evs = await asyncio.to_thread(self.bridge.bus.since, self.note_last, 0.3)
            for ev in evs:
                self.note_last = ev["id"]
                if ev["type"] == "live_note" and ev.get("call") == self.call_id:
                    print(f"      [note] {ev['text'].splitlines()[0][:110]}")
                    await self.send({"type": "conversation.item.create", "item": {
                        "type": "message", "role": "system", "content": [{"type": "input_text", "text": ev["text"]}]}})
                    if ev.get("respond"):
                        await self.ask_reply()

    async def ask_reply(self):
        self.want_response = True
        await self.flush()

    async def flush(self):
        if self.want_response and not self.responding and self.tools_pending == 0:
            self.want_response = False
            self.responding = True
            await self.send({"type": "response.create"})

    async def heartbeat(self):
        while True:
            await asyncio.sleep(15)
            self.bridge.handle({"cmd": "live_usage", "call": self.call_id, "ref": "hb"})
            self.sink.wait("hb", 2)

    async def on_event(self, ev):
        t = ev["type"]
        if t == "input_audio_buffer.speech_started":
            if self.audio_started and self.item:  # barge-in: tell the server how much was "heard"
                heard = min(self.audio_ms, (time.time() - self.audio_started) * 1000)
                await self.send({"type": "conversation.item.truncate", "item_id": self.item, "content_index": 0,
                                 "audio_end_ms": int(heard)})
                print(f"      [barge-in] cut Saarthi off after {heard / 1000:.1f} s")
                self.audio_started = None
        elif t == "response.created":
            self.responding = True
            self.audio_ms = 0
        elif t == "response.output_audio.delta":
            if self.first_audio is None and self.speech_end:
                self.first_audio = time.time()
                lat = self.first_audio - self.speech_end
                self.latencies.append(lat)
                print(f"      [first audio {lat:.2f} s after the end of speech]")
            if self.audio_started is None:
                self.audio_started = time.time()
            self.item = ev.get("item_id")
            self.audio_ms += len(base64.b64decode(ev["delta"])) / 2 / RATE * 1000
        elif t == "response.output_audio_transcript.done":
            self.said.append(ev.get("transcript", ""))
            print(f"    Saarthi: {ev.get('transcript', '')}")
        elif t == "conversation.item.input_audio_transcription.completed":
            self.heard.append(ev.get("transcript", ""))
            print(f"    (heard: {ev.get('transcript', '').strip()})")
            if ev.get("usage"):
                self.cost += live.transcription_cost(ev["usage"])
        elif t == "response.function_call_arguments.done":
            self.tools_pending += 1
            asyncio.create_task(self.tool(ev["name"], ev.get("arguments") or "{}", ev["call_id"]))
        elif t == "response.done":
            self.responding = False
            r = ev.get("response") or {}
            if r.get("status") == "cancelled":
                self.cancelled += 1
                print("      [reply cancelled by barge-in]")
            self.cost += live.cost(self.bridge.live.model, r.get("usage"))
            self.bridge.live.usage(self.call_id, r.get("usage"))
            if any(o.get("type") == "function_call" for o in r.get("output") or []):
                self.want_response = True
            await self.flush()
        elif t == "error":
            print(f"      [error] {ev.get('error')}")

    async def tool(self, name, raw, call_id):
        args = json.loads(raw or "{}")
        self.refs += 1
        ref = f"t{self.refs}"
        cmd = {"run_task": {"cmd": "run", "via": "live", "task": args.get("task", ""), "when": args.get("when", "now"),
                            "auto": False},
               "stop_task": {"cmd": "stop"},
               "answer_approval": {"cmd": "answer", "pending": args.get("id", ""), "approved": bool(args.get("approved")),
                                   "reason": args.get("reason", ""), "via": "voice"},
               "status": {"cmd": "status"}}.get(name, {"cmd": "nope"})
        self.bridge.handle({**cmd, "ref": ref})
        result = await asyncio.to_thread(self.sink.wait, ref)
        self.tool_log.append((name, args, result))
        print(f"      [tool] {name}({json.dumps(args, ensure_ascii=False)}) -> {json.dumps(result, ensure_ascii=False)[:140]}")
        await self.send({"type": "conversation.item.create", "item": {"type": "function_call_output", "call_id": call_id,
                                                                       "output": json.dumps(result)}})
        self.tools_pending -= 1
        await self.flush()


async def run_scenario(n: int, args, key: str, cache: Path, totals: dict) -> dict:
    import websockets
    title, turns = SCENARIOS[n]
    print(f"\n=== {n}. {title}")
    task_log: list[str] = []
    sink = Sink()
    tmp = tempfile.mkdtemp()
    bridge = Bridge(sink, run_task=fake_engine(task_log), make_args=lambda t, o: o, runs_dir=Path(tmp),
                    permissions_fn=lambda: {})
    owner = "mac"
    if turns and turns[0][0] == "owner":
        owner, turns = turns[0][1], turns[1:]
    bridge.live.configure(args.model, args.voice, 600)
    start = bridge.live.start(owner)
    url = f"wss://api.openai.com/v1/realtime?model={start['model']}"
    async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {key}"}, max_size=None) as ws:
        call = Call(ws, bridge, sink, start["call"], args.budget)
        await call.send({"type": "session.update", "session": start["session"]})
        bg = [asyncio.create_task(call.pump()), asyncio.create_task(call.notes()), asyncio.create_task(call.heartbeat())]
        await asyncio.sleep(1.0)
        t0 = time.time()
        for turn in turns:
            if totals["cost"] + call.cost > args.budget:
                print(f"  !! budget of ${args.budget:.2f} reached: stopping")
                break
            kind = turn[0]
            if kind == "wait":
                await asyncio.sleep(turn[1])
            elif kind == "wait_confirm":
                for _ in range(300):
                    if bridge.runner.open_confirm():
                        break
                    await asyncio.sleep(0.1)
            elif kind == "wait_end":
                for _ in range(600):
                    if not bridge.runner.running and not call.responding and call.tools_pending == 0:
                        break
                    await asyncio.sleep(0.1)
                await asyncio.sleep(3)
            elif kind == "tap":
                ask = bridge.runner.open_confirm()
                if ask:
                    print(f"    (taps Allow on: {ask['intent']})")
                    bridge.runner.try_answer(ask["pending"], {"approved": turn[1]})
            elif kind == "barge":
                _, voice, words, after_ms = turn
                for _ in range(200):  # wait until Saarthi has been "speaking" for after_ms
                    if call.audio_started and (time.time() - call.audio_started) * 1000 >= after_ms:
                        break
                    await asyncio.sleep(0.05)
                print(f"  You (over Saarthi): {words}")
                await call.say(speech(voice, words, cache))
            else:
                voice, words = turn
                print(f"  You: {words}")
                await call.say(speech(voice, words, cache))
                await asyncio.sleep(0.5)
        await asyncio.sleep(2)
        secs = time.time() - t0
        for b in bg:
            b.cancel()
    bridge.runner.stop()
    bridge.live.end(start["call"])
    out = {"n": n, "seconds": round(secs), "cost": round(call.cost, 4), "latencies": [round(x, 2) for x in call.latencies],
           "tools": [(name, a) for name, a, _ in call.tool_log], "tasks": task_log, "cancelled": call.cancelled}
    lat = sorted(call.latencies)
    print(f"  -> {secs:.0f} s, ${call.cost:.4f}; first-audio latency "
          + (f"median {lat[len(lat) // 2]:.2f} s, max {lat[-1]:.2f} s" if lat else "n/a")
          + f"; tasks the engine got: {task_log}")
    totals["cost"] += call.cost
    totals["seconds"] += secs
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("only", nargs="*", type=int, help="scenario numbers (default: all)")
    ap.add_argument("--list", action="store_true", help="show the scenarios and make the audio; call nothing")
    ap.add_argument("--model", default=live.DEFAULT_MODEL, choices=live.MODELS)
    ap.add_argument("--voice", default=live.DEFAULT_VOICE, choices=live.VOICES)
    ap.add_argument("--budget", type=float, default=0.50, help="stop when the estimated cost reaches this (USD)")
    ap.add_argument("--json", type=Path, help="write the results here")
    args = ap.parse_args()
    cache = Path(tempfile.gettempdir()) / "saarthi-live-check"
    cache.mkdir(exist_ok=True)
    chosen = args.only or sorted(SCENARIOS)
    if args.list:
        for n in chosen:
            title, turns = SCENARIOS[n]
            print(f"{n}. {title}")
            for t in turns:
                if t[0] in ("Rishi", "Lekha"):
                    pcm = speech(t[0], t[1], cache)
                    print(f"     {t[0]}: {t[1]}  ({len(pcm) / 2 / RATE:.1f} s)")
                elif t[0] == "barge":
                    print(f"     (over Saarthi) {t[1]}: {t[2]}")
                else:
                    print(f"     [{' '.join(map(str, t))}]")
        return
    key = api_key()
    if not key:
        sys.exit("No API key: set OPENAI_API_KEY, or save one in the Saarthi app (Settings > General).")
    totals = {"cost": 0.0, "seconds": 0.0}
    results = []
    for n in chosen:
        results.append(asyncio.run(run_scenario(n, args, key, cache, totals)))
        if totals["cost"] >= args.budget:
            break
    mins = totals["seconds"] / 60
    print(f"\nTotal: {mins:.1f} min, ${totals['cost']:.3f} (${totals['cost'] / max(mins, 0.01):.3f} a minute) on {args.model}")
    if args.json:
        args.json.write_text(json.dumps({"model": args.model, "results": results, **totals}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
