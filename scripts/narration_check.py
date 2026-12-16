"""Walk the "talk while working" scenarios through the real bridge and narrator, with scripted
tasks instead of the planner: no API calls, nothing touches the Mac. Time runs 5x faster.

    python scripts/narration_check.py          # all scenarios
    python scripts/narration_check.py A E      # some

Prints, per scenario, what would be said (and when, in task seconds) and what is only shown.
"""

from __future__ import annotations

import io
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from saarthi import narrator  # noqa: E402
from saarthi.bridge import Bridge  # noqa: E402

SCALE = 5.0
EMAILS = ("- **Amagi**: Postal ballot notice. Vote by Friday.\n"
          "- **HDFC Bank**: Card statement for November.\n"
          "- **Priya Shah**: Dinner on Friday? Asks if 8 pm works.")


class Clock:
    def __init__(self):
        self.t0 = time.time()

    def __call__(self) -> float:
        return self.t0 + (time.time() - self.t0) * SCALE


def wait_until(t0: float, secs: float) -> None:
    """Sleep until `secs` task-seconds after t0 (task time runs SCALE x faster)."""
    left = (secs - (CLOCK() - t0)) / SCALE
    if left > 0:
        time.sleep(left)


CLOCK = Clock()


def emails(args, io_):
    t0 = CLOCK()
    wait_until(t0, 3)
    n = io_.step("Opening your unread emails in Gmail", app="Gmail", phase=True)
    wait_until(t0, 4)
    io_.step("Opening your unread emails in Gmail", "ok", n)
    wait_until(t0, 16)
    io_.tell("Found 3 unread", "milestone")
    for i, (at, gist) in enumerate([(28, "First one's from Amagi, about a postal ballot"),
                                    (40, "Second is your HDFC card statement"),
                                    (52, "Third, Priya asks if dinner at 8 works")]):
        n = io_.step(f"Opening email {i + 1}", app="Gmail")
        wait_until(t0, at)
        io_.step("", "ok", n)
        io_.tell(gist, "finding")
    wait_until(t0, 70)
    return {"outcome": "finished", "route": "planner", "final_text": "Read your 3 unread emails.",
            "answer": EMAILS, "actions": 7, "model_calls": 5, "wall_secs": 70}


def volume(args, io_):
    n = io_.step("Setting the volume to 30")
    io_.step("", "ok", n)
    return {"outcome": "finished", "route": "rules", "final_text": "Volume set to 30.", "actions": 1,
            "model_calls": 0, "wall_secs": 0.05}


def note(args, io_):
    t0 = CLOCK()
    wait_until(t0, 3)
    n = io_.step("Opening Notes", app="Notes", phase=True)
    wait_until(t0, 5)
    io_.step("", "ok", n)
    wait_until(t0, 5.5)
    return {"outcome": "finished", "route": "planner", "final_text": "Made a note called Groceries.",
            "actions": 2, "model_calls": 1, "wall_secs": 5.5}


def screen(args, io_):
    t0 = CLOCK()
    wait_until(t0, 4)
    io_.step("Switching to screenshots", "ok")
    n = io_.step("Working on the screen with screenshots", phase=True, long_step=True)  # as pipeline.py
    for at, line in [(12, "Opening the Excalidraw canvas"), (20, "Choosing the pencil tool"),
                     (28, "Drawing the cat's head"), (36, "Adding the ears and whiskers")]:
        wait_until(t0, at)
        io_.tell(line, "milestone")
    wait_until(t0, 42)
    io_.step("", "ok", n)
    return {"outcome": "finished", "route": "planner->screen", "final_text": "Drew a cat in Excalidraw.",
            "actions": 30, "model_calls": 12, "wall_secs": 42}


def run(bridge: Bridge, task: str, via: str, fn, during=None) -> list[dict]:
    bridge.runner.run_task = lambda t, a, io_: fn(a, io_)
    first = bridge.bus.last_id
    bridge.handle({"cmd": "run", "task": task, "via": via, "auto": True})
    t0 = CLOCK()
    while bridge.runner.running:
        if during:
            during(CLOCK() - t0)
        time.sleep(0.05)
    time.sleep(0.4)
    evs = [e for e in bridge.bus.since(first, 0)]
    start = next(e["ts"] for e in evs if e["type"] == "task_start")
    for e in evs:
        e["_t"] = (e["ts"] - start) * SCALE
    return evs


def show(name: str, evs: list[dict]) -> None:
    print(f"\n== {name}")
    for e in evs:
        if e["type"] == "say":
            text = e["text"] or "(chime)"
            print(f"  {e['_t']:5.1f}s  SAY   {e['kind']:<9} {text}")
        elif e["type"] == "tell":
            print(f"  {e['_t']:5.1f}s  show  {e['kind']:<9} {e['text']}")
        elif e["type"] == "say_clear":
            print(f"  {e['_t']:5.1f}s  (stop talking, drop what's waiting)")


def main(which: list[str]) -> None:
    b = Bridge(io.StringIO(), run_task=lambda *a: {}, permissions_fn=lambda: {})
    narrator_ = b.runner.narrator
    narrator_.clock = CLOCK
    b.live.clock = CLOCK
    want = set(which) or set("ABCDEFG")

    if "A" in want:
        show("A. Live call / voice: read my first 3 unread emails and tell me",
             run(b, "read my first 3 unread emails and tell me", "voice", emails))
    if "B" in want:
        show("B1. volume 30 (spoken)", run(b, "volume 30", "voice", volume))
        show("B2. a 5.5 s planner task (typed)", run(b, "make a note called Groceries", "typed", note))
    if "C" in want:
        show("C. a 42 s screen-route task (typed)", run(b, "draw a cat in excalidraw", "typed", screen))
    if "D" in want:
        b.handle({"cmd": "narrator", "mic_busy": True})
        show("D. on a Meet call (another app has the mic), typed",
             run(b, "read my first 3 unread emails and tell me", "typed", emails))
        b.handle({"cmd": "narrator", "mic_busy": False})
    if "E" in want:
        talk = {"on": False, "off": False}

        def during(t):
            if t >= 17 and not talk["on"]:
                talk["on"] = True
                b.handle({"cmd": "narrator", "talking": True})
            if t >= 33 and not talk["off"]:
                talk["off"] = True
                b.handle({"cmd": "narrator", "talking": False})
        show("E. the person talks from 17 s to 33 s", run(b, "read my first 3 unread emails and tell me", "voice",
                                                          emails, during))
    if "F" in want:
        b.handle({"cmd": "narrator", "level": "quiet"})
        show("F. Quiet", run(b, "read my first 3 unread emails and tell me", "voice", emails))
        b.handle({"cmd": "narrator", "level": "normal"})
    if "G" in want:
        evs = run(b, "read my first 3 unread emails and tell me", "voice", emails)
        shown = [e["text"] for e in evs if e["type"] == "tell"] + [e["text"] for e in evs if e["type"] == "step"
                                                                   and e.get("phase")]
        said = [e["text"] for e in evs if e["type"] == "say" and e["kind"] in ("milestone", "finding", "slow", "long")]
        missing = [s for s in said if s.rstrip(".") not in {x.rstrip(".") for x in shown}]
        print(f"\n== G. voice off: every spoken line is also shown: {'yes' if not missing else missing}"
              f" ({len(shown)} shown, {len(said)} spoken)")
    b.close()
    print(f"\n(gap {narrator.GAP}, grace {narrator.GRACE}, long line at {narrator.LONG_TASK_SECS:g} s)")


if __name__ == "__main__":
    main([a.upper() for a in sys.argv[1:]])
