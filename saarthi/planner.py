"""Route 3: an AI planner with exact tools and no screenshots (OpenAI Responses API).

Speed and token habits (several borrowed from Freefall):
- the current UI list is attached to the task, so the model can act on [ids] at once
- it puts all its actions plus `done` in one reply; they run in order and stop at the first failure
- an element list is only re-sent after the UI changed or something failed, and only if it differs
  from the last one sent
- every executed step is recorded so a confirmed run can be replayed later with no model (recipes)
"""

from __future__ import annotations

import json
import re
import time

from saarthi import overlay_client as fx
from saarthi.console import ConsoleIO
from saarthi.errors import API_RETRIES, API_TIMEOUT
from saarthi.intents import place_of, progress
from saarthi.tools import (
    BY_ELEMENT,
    PLANNER_PROMPT,
    QUIET,
    READ_ONLY,
    TERMINAL_APPS,
    TOOLS,
    UI_CHANGING,
    execute_tool,
    gate,
    label_for,
)

# A task that asks for information: it isn't finished until it's answered (done's `answer`).
_QUESTION = re.compile(
    r"\?\s*$|^(what|what's|whats|which|who|whose|when|where|why|how|is there|are there|do i have|did i)\b|"
    r"\b(tell me|let me know|summari[sz]e|summary of|find|check|read|list|look up|how many|how much|"
    r"what is|what are|batao|bata do|kya hai|kitne|kitna)\b", re.I)
NO_ANSWER_WARNING = "[planner] warning: the task asks for information, but the model finished without an answer"


def asks_for_information(task: str) -> bool:
    return bool(_QUESTION.search((task or "").strip()))


FOLLOWUP_MAX_WORDS = 15


def clean_followup(text, task) -> tuple[str, str | None]:
    """done's followup and followup_task, checked: one sentence of at most FOLLOWUP_MAX_WORDS
    words (a longer one is chatter, so it's dropped, not cut), and a task only for an offer."""
    t = " ".join(text.split()) if isinstance(text, str) else ""
    if not t or len(t.split()) > FOLLOWUP_MAX_WORDS:
        return "", None
    job = " ".join(task.split())[:300] if isinstance(task, str) and task.strip() else None
    return t, (job if t.endswith("?") else None)
# What a recipe replays: anything that acts. Lookups are only for the model's benefit.
RECORDED = {"run_shell", "run_applescript", "run_shortcut", "open_app", "open_url", "press_menu",
            "press", "fill", "key", "type_text", "wait", "highlight", "clear_highlights", "media_key"}
UI_UNCHANGED = "Current UI: unchanged since the last list; its ids are still valid."
# Lookups the model makes for itself: in the raw log ("Details"), not in the step timeline.
NOT_A_STEP = {"get_ui", "list_menus", "app_dictionary", "list_shortcuts", "wait", "clear_highlights"}
TELL_KINDS = ("milestone", "finding")


def ui_context(ax, limit: int = 60) -> str:
    """Compact element list of the app being worked on.
    Skips terminals/IDEs: that's where this agent runs, and it can hold secrets."""
    front = ax.frontmost()
    if front in TERMINAL_APPS:
        return f"(Frontmost app is {front}, the agent's own terminal; its UI is not shown. Open the target app first.)"
    try:
        return "Current UI (ids valid until the next UI list):\n" + ax.snapshot(None, None, limit=limit)
    except Exception as e:
        return f"(Could not read the UI: {e})"


def _out(call_id: str, text: str) -> dict:
    return {"type": "function_call_output", "call_id": call_id, "output": text}


def run_planner(task: str, args, log, io=None, client=None, ax=None) -> tuple[str, str, dict]:
    """Returns (outcome, final_text, stats).
    outcome: finished | escalate | max_steps | rejected
    stats["steps"]: executed steps, in the form recipes.py replays.
    stats["answer"]: what the task asked for (markdown), when it asked for information."""
    if client is None:
        from openai import OpenAI
        client = OpenAI(timeout=API_TIMEOUT, max_retries=API_RETRIES)
    if ax is None:
        from saarthi.accessibility import AX
        ax = AX()
    io = io or ConsoleIO(args.auto)
    stats: dict = dict(model_calls=0, actions=0, model_secs=0.0, action_secs=0.0, input=0, output=0, failed=0, steps=[],
                       answer="", followup="", followup_task=None, warnings=[], tells=0, tell_only_turns=0)

    last_ui = ui_context(ax)
    context = f"Frontmost app: {ax.frontmost()}. Running apps: {', '.join(ax.running_apps())}.\n{last_ui}"
    next_input: list = [{"role": "user", "content": f"{task}\n\n{context}"}]
    prev = None
    final = ""
    place = ax.frontmost()   # the app or site being worked in: a step elsewhere starts a new phase
    read_before = False

    for step in range(1, args.max_steps + 1):
        io.checkpoint()
        t0 = time.time()
        kw: dict = dict(model=args.model, instructions=PLANNER_PROMPT, tools=TOOLS, input=next_input)
        if prev:
            kw["previous_response_id"] = prev
        if args.effort:
            kw["reasoning"] = {"effort": args.effort}
        resp = client.responses.create(**kw)
        dt = time.time() - t0
        prev = resp.id
        stats["model_calls"] += 1
        stats["model_secs"] += dt
        if resp.usage:
            stats["input"] += resp.usage.input_tokens or 0
            stats["output"] += resp.usage.output_tokens or 0

        calls = [o for o in resp.output if o.type == "function_call"]
        if resp.output_text:
            final = resp.output_text.strip()
        io.say(f"  [ai {step}] {dt:.1f}s, {len(calls)} call(s)" + (f" — {final}" if final and not calls else ""))
        if not calls:
            return "finished", final, stats
        if all(c.name == "tell_user" for c in calls):
            stats["tell_only_turns"] += 1  # the prompt forbids it: it costs a whole extra model call

        outputs: list = []
        stop = None          # (outcome, text)
        failed = False       # an action failed: skip the rest of this batch
        ui_changed = False
        for c in calls:
            if stop or failed:  # every call needs an answer, but nothing runs after a stop/failure
                why = "Not executed: an earlier action in this turn failed." if failed else "Not executed."
                outputs.append(_out(c.call_id, why))
                continue
            try:
                a = json.loads(c.arguments or "{}")
            except json.JSONDecodeError as e:
                outputs.append(_out(c.call_id, f"ERROR bad JSON arguments: {e}"))
                failed = True
                continue

            if c.name == "tell_user":  # costs no turn: it rides along with the reply's actions
                text = " ".join(str(a.get("text") or "").split())[:200]
                if text:
                    stats["tells"] += 1
                    io.say(f"    tell ({a.get('kind') or 'milestone'}): {text}")
                    if hasattr(io, "tell"):
                        io.tell(text, a.get("kind") if a.get("kind") in TELL_KINDS else "milestone")
                outputs.append(_out(c.call_id, "ok"))
                continue
            if c.name == "done":
                final = a.get("summary", "") or final
                answer = (a.get("answer") or "").strip() if isinstance(a.get("answer"), str) else ""
                stats["answer"] = answer[:8000]
                stats["followup"], stats["followup_task"] = clean_followup(a.get("followup"), a.get("followup_task"))
                outputs.append(_out(c.call_id, "ok"))
                stop = ("finished", final)
                io.say(f"    done: {final}")
                if not answer and asks_for_information(task):
                    # Asking again would cost another model call and could loop: report it, don't retry.
                    stats["warnings"].append("no_answer")
                    io.say(NO_ANSWER_WARNING)
                    log.action(route="planner", step=step, action="warning", input={}, ok=None,
                               output="question task finished without an answer")
                continue
            if c.name == "use_screen":
                io.step(progress(c.name, a), "ok")
                io.say(f"    {label_for(c.name, a, ax)}")
                outputs.append(_out(c.call_id, "Handing over."))
                stop = ("escalate", f"{a.get('reason', '')}. Progress so far: {a.get('progress', '')}")
                continue

            label_of = ax.label_of if ax is not None else None
            shown = c.name not in NOT_A_STEP
            if args.dry_run and c.name not in READ_ONLY:
                io.step(progress(c.name, a, label_of), "dry")
                io.say(f"    [dry-run] would run {label_for(c.name, a, ax)}")
                log.action(route="planner", step=step, action=c.name, input=a, ok=None, output="dry-run")
                outputs.append(_out(c.call_id, "DRY RUN: not executed. Assume it succeeded and continue."))
                continue

            io.checkpoint()
            approved, reason = gate(io, c.name, a, ax)
            if not approved:
                io.step(progress(c.name, a, label_of), "fail" if reason is None else "skipped")
                if reason is None:
                    stop = ("rejected", label_for(c.name, a, ax))
                    outputs.append(_out(c.call_id, "User stopped the run."))
                else:
                    outputs.append(_out(c.call_id, f"User rejected this action: {reason}"))
                    failed = True
                continue

            # remember what an [id] pointed at, for replay (ids are renumbered every run)
            target = None
            if c.name in BY_ELEMENT:
                target = dict(app=getattr(ax, "cache_app", "") or None, label=ax.label_of(int(a.get("id", -1))))
            if c.name not in QUIET:
                fx.status(label_for(c.name, a, ax)[:110])
            # A new phase (another app or site, the first reading) is what the narrator may say aloud.
            where = place_of(c.name, a)
            phase = bool(where and where != place) or (c.name == "read_text" and not read_before)
            if shown and where:
                place = where
            if c.name == "read_text":
                read_before = True
            n = io.step(progress(c.name, a, label_of), app=where or place, phase=phase) if shown else None
            a0 = time.time()
            try:
                ok, out = execute_tool(c.name, a, ax)
            except Exception as e:  # report back so the model can adapt
                ok, out = False, f"{type(e).__name__}: {e}"
            if n is not None:
                io.step(progress(c.name, a, label_of), "ok" if ok else "fail", n)
            if c.name == "get_ui":
                last_ui = ""  # the model now holds that list's ids, so never answer "unchanged"
            if c.name in UI_CHANGING:
                ui_changed = True
                time.sleep(0.4)  # let the UI react before the next read
            secs = time.time() - a0
            stats["actions"] += 1
            stats["action_secs"] += secs
            if ok and c.name in RECORDED:
                stats["steps"].append(dict(tool=c.name, args=a, **({"target": target} if target else {})))
            log.action(route="planner", step=step, action=c.name, input=a, ok=ok, output=out[:300],
                       secs=round(secs, 3))
            outputs.append(_out(c.call_id, out if ok else f"ERROR: {out}"))
            if not ok:
                failed = True
                stats["failed"] += 1

        if stop:
            return stop[0], stop[1], stats
        # re-attach the UI so the next reply can act on [ids] without a get_ui round trip,
        # but don't spend tokens re-sending a list the model already has
        if ui_changed or failed:
            ui = ui_context(ax)
            outputs.append({"role": "user", "content": UI_UNCHANGED if ui == last_ui else ui})
            last_ui = ui
        next_input = outputs

    return "max_steps", final, stats
