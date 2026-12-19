"""Route 4 (default): screenshots + mouse/keyboard through OpenAI's computer tool
(Responses API, tools=[{"type": "computer"}]). The SDK's ComputerToolset runs each
computer_call's batched actions in order and attaches the screenshot; this module
supplies the Mac driver and the loop."""

from __future__ import annotations

import os
import time

from saarthi import overlay_client as fx
from saarthi.errors import API_RETRIES, API_TIMEOUT
from saarthi.intents import describe_screen
from saarthi.keyboard import Modifiers, map_key, type_text
from saarthi.narrator import screen_milestone
from saarthi.runlog import describe
from saarthi.safety import RISKY_KEYS
from saarthi.screen import ALREADY_TYPED, MEDIA_TYPE, Screen, clamp_scroll, img_b64, skip_retype

PROMPT = """You are operating a real macOS computer for the user.
- It's a Mac: use the Command key (cmd) for shortcuts. cmd+space opens Spotlight; cmd+l focuses a browser address bar; cmd+t opens a tab.
- Prefer keyboard shortcuts over hunting for small UI targets.
- When there is a lot of text to read and it would take scrolling, first zoom the app out (cmd+minus, a few times) while the text stays legible, so one screenshot covers more. If it still doesn't fit, scroll a little under one screen per step: you only see the screen as it is at the end of a step, so never put two scrolls in one step while reading. Put the zoom back (cmd+0) when you're done reading.
- After each step, check the screenshot to confirm it worked; if not, try a different approach rather than repeating the same click.
- Ignore the terminal window running this agent.
- Never enter passwords, buy things, send messages, or delete anything unless the task says to. At a login, CAPTCHA or 2FA screen, stop and say so.
- When finished (or stuck), stop using the computer and reply with a short summary."""


# Each call is chained to the last (previous_response_id), so OpenAI counts every earlier screenshot
# again on every call: by call 60 a call carries the whole run. Every WINDOW steps the chain starts
# over with the task, what was done so far and the current screenshot, so cost grows in a straight
# line. SAARTHI_SCREEN_WINDOW=0 keeps one chain for the whole run.
WINDOW = int(os.environ.get("SAARTHI_SCREEN_WINDOW", 10))


def _screenshot_url(outputs: list) -> str | None:
    """The image of the latest screenshot in a step's computer_call_output items."""
    for item in reversed(outputs):
        out = item.get("output") if isinstance(item, dict) else getattr(item, "output", None)
        url = out.get("image_url") if isinstance(out, dict) else getattr(out, "image_url", None)
        if url:
            return url
    return None


def fresh_start(task: str, said: list[str], actions: int, url: str, recent: list[str] | None = None) -> list[dict]:
    """A new chain: the task, what was done, and the screen as it is now."""
    done = "; ".join(dict.fromkeys(said))[-1500:] or "(none)"
    last = "; ".join(recent or [])[-1200:] or "(none)"
    text = (f"{task}\n\nYou already worked on this ({actions} actions). Your notes so far: {done}\n"
            f"Your last actions: {last}\n"
            "The screenshot shows the screen now. Continue from here; don't redo what's done.")
    return [{"role": "user", "content": [{"type": "input_text", "text": text},
                                         {"type": "input_image", "image_url": url}]}]


def _mods(keys: list[str] | None) -> str | None:
    return "+".join(keys) if keys else None


class MacDriver:
    """ComputerDriver for the local Mac. Coordinates arrive in screenshot space."""

    def __init__(self, screen: Screen, log, settle: float):
        self.screen, self.log, self.settle = screen, log, settle

    def _to(self, x: int, y: int) -> tuple[float, float]:
        return self.screen.to_logical([x, y])

    def click(self, action) -> None:
        import pyautogui
        button = {"left": "left", "right": "right", "wheel": "middle"}.get(action.button)
        if button is None:  # back/forward mouse buttons: browser shortcuts instead
            pyautogui.hotkey("command", "[" if action.button == "back" else "]")
            return
        fx.glide(*self._to(action.x, action.y))
        with Modifiers(_mods(action.keys)):
            pyautogui.click(button=button)
        fx.click(*pyautogui.position())

    def double_click(self, action) -> None:
        import pyautogui
        fx.glide(*self._to(action.x, action.y))
        with Modifiers(_mods(action.keys)):
            pyautogui.click(clicks=2, interval=0.08)
        fx.click(*pyautogui.position())

    def drag(self, action) -> None:
        import pyautogui
        pts = [self._to(p.x, p.y) for p in action.path]
        if len(pts) < 2:
            raise ValueError("drag needs at least two points")
        fx.glide(*pts[0])
        fx.send(t="track", secs=0.3 * len(pts) + 0.5)
        with Modifiers(_mods(action.keys)):
            pyautogui.mouseDown()
            for p in pts[1:]:
                pyautogui.moveTo(*p, duration=0.25)
            pyautogui.mouseUp()

    def keypress(self, action) -> None:
        import pyautogui
        pyautogui.hotkey(*[map_key(k) for k in action.keys], interval=0.03)

    def move(self, action) -> None:
        fx.glide(*self._to(action.x, action.y))

    def scroll(self, action) -> None:
        import pyautogui
        fx.glide(*self._to(action.x, action.y))
        # scroll_x/scroll_y are pixels (positive y = down); pyautogui on macOS scrolls in lines
        sy = clamp_scroll(action.scroll_y or 0, self.screen.shot_h)
        sx = clamp_scroll(action.scroll_x or 0, self.screen.shot_w)
        with Modifiers(_mods(action.keys)):
            if sy:
                pyautogui.scroll(-max(1, round(abs(sy) / 10)) * (1 if sy > 0 else -1))
            if sx:
                pyautogui.hscroll(max(1, round(abs(sx) / 10)) * (1 if sx > 0 else -1))

    def type(self, action) -> None:
        if skip_retype(action.text):
            self.log.action(route="screen", action="type_skipped", output=ALREADY_TYPED)
            return
        type_text(action.text)

    def wait(self, action) -> None:
        time.sleep(1.0)

    def screenshot(self) -> dict:
        b64 = img_b64(self.screen.grab_settled(self.settle))
        self.log.screenshot(b64)
        return {"type": "computer_screenshot", "image_url": f"data:{MEDIA_TYPE};base64,{b64}"}


def action_view(action) -> tuple[str, dict]:
    """(name, input dict in the shape RunLog.mark expects)."""
    d = action.model_dump(exclude_none=True)
    name = d.pop("type")
    if "x" in d and "y" in d:
        d["coordinate"] = [d.pop("x"), d.pop("y")]
    if name == "drag" and d.get("path"):
        path = d.pop("path")
        d["start_coordinate"] = [path[0]["x"], path[0]["y"]]
        d["coordinate"] = [path[-1]["x"], path[-1]["y"]]
    return name, d


def run_screen_openai(task: str, args, log, io) -> tuple[str, str, dict]:
    """Returns (outcome, final_text, stats)."""
    import pyautogui
    from openai import OpenAI
    from openai.lib.computer import ComputerToolset, ComputerUseError

    screen = Screen(args.width)
    client = OpenAI(timeout=API_TIMEOUT, max_retries=API_RETRIES)
    toolset = ComputerToolset(MacDriver(screen, log, args.settle))
    io.say(f"[screen] OpenAI {args.model}; screenshots {screen.shot_w}x{screen.shot_h}. "
           "Abort: Ctrl+C, or slam the mouse into a screen corner.")

    stats: dict = dict(model_calls=0, actions=0, model_secs=0.0, input=0, output=0)
    recent: list[str] = []
    state = {"step": 0, "rejected": ""}

    def before_action(action) -> bool:
        io.checkpoint()
        name, inp = action_view(action)
        if name == "screenshot":
            return True
        label = describe(name, inp)
        risk = "delete key combo" if name == "keypress" and RISKY_KEYS.search("+".join(inp.get("keys", []))) else ""
        if name == "wait":
            io.say(f"    {label}")
        else:
            approved, _ = io.confirm(label, risk, describe_screen(name, inp))
            if not approved:
                state["rejected"] = label
                return False
            if io.auto and not risk:
                io.say(f"    {label}")
        log.mark(name, inp)
        fx.status(f"screen: {label}"[:110])
        rec = {"route": "screen", "step": state["step"], "action": name, "input": inp}
        if "coordinate" in inp:
            rec["screen_pts"] = [round(v) for v in screen.to_logical(inp["coordinate"])]
        log.action(**rec)
        stats["actions"] += 1
        recent.append(label)
        del recent[:-12]  # the last few actions, for a fresh start (fresh_start)
        return True

    def approve_safety(call) -> bool:
        msgs = "; ".join(f"[{c.code}] {c.message}" for c in call.pending_safety_checks)
        return io.confirm(f"continue despite the model's safety check: {msgs}", "safety check",
                          "Continue even though the model flagged a safety check?")[0]

    base: dict = dict(model=args.model, tools=[{"type": "computer"}], instructions=PROMPT)
    if args.screen_effort:
        base["reasoning"] = {"effort": args.screen_effort}

    outcome, final = "max_steps", ""
    next_input: object = task
    prev = None
    said: list[str] = []
    try:
        for step in range(1, args.screen_steps + 1):
            state["step"] = step
            io.checkpoint()
            t0 = time.time()
            resp = client.responses.create(**base, input=next_input,
                                           **({"previous_response_id": prev} if prev else {}))
            dt = time.time() - t0
            prev = resp.id
            stats["model_calls"] += 1
            stats["model_secs"] += dt
            if resp.usage:
                stats["input"] += resp.usage.input_tokens or 0
                stats["output"] += resp.usage.output_tokens or 0
            if resp.output_text:
                final = resp.output_text.strip()
                said.append(final[:200])
                io.say(f"  [screen {step}] {final}")

            calls = [item for item in resp.output if item.type == "computer_call"]
            if calls and resp.output_text:
                screen_milestone(io, resp.output_text)
            n = sum(len(c.actions or ([c.action] if c.action else [])) for c in calls)
            io.say(f"  [screen {step}] model call {dt:.1f}s, {n} action(s)")
            if not calls:
                outcome = "finished" if resp.status == "completed" else f"stopped ({resp.status})"
                break
            next_input = [toolset.execute(c, before_action=before_action, approve_safety_checks=approve_safety)
                          for c in calls]
            url = _screenshot_url(next_input) if WINDOW and step % WINDOW == 0 else None
            if url:  # start a fresh chain: earlier screenshots aren't counted again
                next_input, prev = fresh_start(task, said, stats["actions"], url, recent), None
                io.say(f"  [screen {step}] fresh context (keeps the cost down)")
    except ComputerUseError as e:
        outcome = "rejected" if state["rejected"] else "error"
        final = final or str(e)
        io.say(f"Stopped: {e}" + (f" ({state['rejected']})" if state["rejected"] else ""))
    except (KeyboardInterrupt, pyautogui.FailSafeException):
        outcome = "aborted"
        io.say("Aborted.")
    finally:
        toolset.close()
    return outcome, final, stats
