"""Route 4 (with --screen claude): screenshots + mouse/keyboard through Claude's
computer toolset (computer_toolset_20260801). Needs the `claude` extra and
Anthropic credentials (`ant auth login`, or ANTHROPIC_API_KEY)."""

from __future__ import annotations

import time

from saarthi import overlay_client as fx
from saarthi.errors import API_RETRIES, API_TIMEOUT
from saarthi.intents import describe_screen
from saarthi.keyboard import Modifiers, parse_combo, press_combo, type_text
from saarthi.narrator import screen_milestone
from saarthi.runlog import describe
from saarthi.safety import RISKY_KEYS
from saarthi.screen import ALREADY_TYPED, MEDIA_TYPE, Screen, img_b64, skip_retype

# Rough USD per million tokens: input, output, cache read, cache write (5 min)
PRICES = {
    "claude-opus-5-5":   (4.00, 20.00, 0.20, 5.00),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5":  (0.10, 0.50, 0.01, 0.125),
}
# Models that support server-side refusal fallback with "default" routing
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2"}
NO_ASK = {"screenshot", "zoom", "cursor_position", "wait"}
MAX_SCROLL_CLICKS = 15  # one scroll action: a few screens at most

PROMPT = """You are operating a real macOS computer for the user through screenshots, mouse and keyboard.

- The screen is a Mac: use "super" for the Command key (e.g. super+space for Spotlight, super+l for a browser address bar, super+t for a new tab).
- Prefer keyboard shortcuts over hunting for small UI targets. Spotlight (super+space) is the fastest way to open apps.
- When a target is small or ambiguous, zoom in before clicking.
- When there is a lot of text to read and it would take scrolling, don't spend a turn per screenful. First zoom the app out (super+minus, a few times) while the text stays legible, and take one screenshot. If it still doesn't fit, put several scroll + screenshot pairs in the same reply, each scroll a little under one screen so no line is missed. Put the zoom back (super+0) when you're done reading.
- End each group of actions with a screenshot so you can verify the result before continuing.
- After each step, state in one short sentence what the screenshot shows and whether the step succeeded. If it didn't, try a different approach rather than repeating the same click.
- Ignore the terminal window running this agent; don't type into it or close it.
- Never enter passwords, make purchases, send messages/emails, or delete things unless the task explicitly says to. If you hit a login, CAPTCHA or 2FA screen, stop and say so.
- When the task is done (or impossible), stop calling tools and give a one-paragraph summary of what happened."""

CLICKS = {
    "left_click": dict(button="left", clicks=1),
    "right_click": dict(button="right", clicks=1),
    "middle_click": dict(button="middle", clicks=1),
    "double_click": dict(button="left", clicks=2),
    "triple_click": dict(button="left", clicks=3),
}


def image_block(img) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": MEDIA_TYPE, "data": img_b64(img)}}


def execute(name: str, inp: dict, screen: Screen, settle: float) -> list | str:
    """Run one toolset member. Returns tool_result content (text or image blocks)."""
    import pyautogui

    if name == "screenshot":
        return [image_block(screen.grab_settled(settle))]
    if name == "zoom":
        screen.grab_settled(settle)
        return [image_block(screen.grab_region(inp["region"]))]
    if name in CLICKS:
        if "coordinate" in inp:
            fx.glide(*screen.to_logical(inp["coordinate"]))
        with Modifiers(inp.get("text")):
            pyautogui.click(interval=0.08, **CLICKS[name])
        fx.click(*pyautogui.position())
        return "OK"
    if name == "left_click_drag":
        fx.glide(*screen.to_logical(inp["start_coordinate"]))
        fx.send(t="track", secs=0.8)
        with Modifiers(inp.get("text")):
            pyautogui.dragTo(*screen.to_logical(inp["coordinate"]), duration=0.5, button="left")
        return "OK"
    if name == "mouse_move":
        fx.glide(*screen.to_logical(inp["coordinate"]))
        return "OK"
    if name == "left_mouse_down":
        pyautogui.mouseDown(button="left")
        return "OK"
    if name == "left_mouse_up":
        pyautogui.mouseUp(button="left")
        return "OK"
    if name == "cursor_position":
        x, y = screen.to_shot(*pyautogui.position())
        return f"X={x}, Y={y}"
    if name == "scroll":
        if "coordinate" in inp:
            fx.glide(*screen.to_logical(inp["coordinate"]))
        amount = min(MAX_SCROLL_CLICKS, max(0, int(inp.get("scroll_amount", 3)))) * 5  # mac wheel "clicks" are tiny
        direction = inp["scroll_direction"]
        with Modifiers(inp.get("text")):
            if direction in ("up", "down"):
                pyautogui.scroll(amount if direction == "up" else -amount)
            else:
                pyautogui.hscroll(amount if direction == "right" else -amount)
        return "OK"
    if name == "type":
        if skip_retype(inp["text"]):
            return ALREADY_TYPED
        type_text(inp["text"])
        return "OK"
    if name == "key":
        press_combo(inp["text"], int(inp.get("repeat", 1)))
        return "OK"
    if name == "hold_key":
        keys = parse_combo(inp["text"])
        for k in keys:
            pyautogui.keyDown(k)
        time.sleep(min(float(inp["duration"]), 300))
        for k in reversed(keys):
            pyautogui.keyUp(k)
        return "OK"
    if name == "wait":
        time.sleep(min(float(inp["duration"]), 300))
        return "OK"
    raise ValueError(f"Unsupported computer action: {name}")


def cost_usd(model: str, stats: dict) -> float | None:
    p = PRICES.get(model)
    if not p:
        return None
    return (stats["input"] * p[0] + stats["output"] * p[1]
            + stats["cache_read"] * p[2] + stats["cache_write"] * p[3]) / 1e6


def run_screen_claude(task: str, args, log, io) -> tuple[str, str, dict]:
    """Returns (outcome, final_text, stats)."""
    import anthropic
    import pyautogui

    model = args.claude_model
    screen = Screen(args.width)
    client = anthropic.Anthropic(timeout=max(API_TIMEOUT, 300), max_retries=API_RETRIES)
    betas = ["thinking-display-updates-2026-08-18"]
    extra: dict = {}
    if model in FALLBACK_MODELS:
        betas.append("server-side-fallback-2026-07-01")
        extra["fallbacks"] = "default"
    effort = args.screen_effort or "medium"
    io.say(f"[screen] Claude {model} (effort {effort}); screenshots {screen.shot_w}x{screen.shot_h}. "
           "Abort: Ctrl+C, or slam the mouse into a screen corner.")

    # Start with a screenshot so the model doesn't spend a turn asking for one.
    first = image_block(screen.grab())
    log.screenshot(first["source"]["data"])
    messages: list = [{"role": "user", "content": [{"type": "text", "text": task}, first]}]
    stats: dict = dict(model_calls=0, actions=0, model_secs=0.0, input=0, output=0, cache_read=0, cache_write=0)
    outcome, final = "max_steps", ""

    try:
        for step in range(1, args.screen_steps + 1):
            io.checkpoint()
            t0 = time.time()
            with client.beta.messages.stream(
                model=model,
                max_tokens=32000,
                system=PROMPT,
                tools=[{"type": "computer_toolset_20260801"}],
                messages=messages,
                thinking={"type": "adaptive", "display": "updates"},
                output_config={"effort": effort},
                cache_control={"type": "ephemeral"},
                betas=betas,
                **extra,
            ) as stream:
                response = stream.get_final_message()
            dt = time.time() - t0
            stats["model_calls"] += 1
            stats["model_secs"] += dt
            u = response.usage
            stats["input"] += u.input_tokens or 0
            stats["output"] += u.output_tokens or 0
            stats["cache_read"] += u.cache_read_input_tokens or 0
            stats["cache_write"] += u.cache_creation_input_tokens or 0
            messages.append({"role": "assistant",
                             "content": [b.model_dump(mode="json", exclude_none=True) for b in response.content]})

            for b in response.content:
                if b.type == "thinking" and getattr(b, "thinking", ""):
                    io.say(f"  [screen {step}] … {b.thinking.strip()}")
                    if response.stop_reason != "end_turn":
                        screen_milestone(io, b.thinking)
                elif b.type == "text" and b.text.strip():
                    final = b.text.strip()
                    io.say(f"  [screen {step}] {final}")
                elif b.type == "fallback":
                    io.say(f"  [screen {step}] (refused by {b.from_.model}; {b.to.model} continued)")

            if response.stop_reason == "refusal":
                outcome = "refusal"
                io.say(f"Model declined: {response.stop_details}")
                break
            calls = [b for b in response.content if b.type == "tool_use"]
            io.say(f"  [screen {step}] model call {dt:.1f}s, {len(calls)} action(s)")
            if not calls:
                outcome = "finished"
                break

            results = []
            failed = stopped = False
            for call in calls:
                base = {"type": "tool_result", "tool_use_id": call.id, "toolset_name": "computer"}
                inp = dict(call.input)
                if failed or stopped:
                    results.append({**base, "is_error": True,
                                    "content": "Not executed: an earlier computer action in this turn failed."})
                    continue
                io.checkpoint()
                label = describe(call.name, inp)
                if call.name in NO_ASK:
                    approved, reason = True, ""
                else:
                    risk = "delete key combo" if call.name == "key" and RISKY_KEYS.search(inp.get("text", "")) else ""
                    approved, reason = io.confirm(label, risk, describe_screen(call.name, inp))
                    if approved and io.auto and not risk:
                        io.say(f"    {label}")
                if not approved:
                    if reason is None:
                        stopped = True
                        outcome = "rejected"
                    results.append({**base, "is_error": True, "content": f"User rejected: {reason or 'stop'}"})
                    failed = True
                    continue

                log.mark(call.name, inp)
                fx.status(f"screen: {label}"[:110])
                rec = {"route": "screen", "step": step, "action": call.name, "input": inp}
                if "coordinate" in inp:
                    rec["screen_pts"] = [round(v) for v in screen.to_logical(inp["coordinate"])]
                a0 = time.time()
                try:
                    content = execute(call.name, inp, screen, args.settle)
                    results.append({**base, "content": content})
                    if call.name == "screenshot":
                        log.screenshot(content[0]["source"]["data"])
                    ok, err = True, None
                except pyautogui.FailSafeException:
                    raise
                except Exception as e:  # report to the model, skip the rest of the batch
                    results.append({**base, "is_error": True, "content": f"{type(e).__name__}: {e}"})
                    failed = True
                    ok, err = False, str(e)
                stats["actions"] += 1
                log.action(**rec, ok=ok, error=err, secs=round(time.time() - a0, 3))
            messages.append({"role": "user", "content": results})
            if stopped:
                break
    except (KeyboardInterrupt, pyautogui.FailSafeException):
        outcome = "aborted"
        io.say("Aborted.")
    stats["cost_usd"] = cost_usd(model, stats)
    return outcome, final, stats
