"""Route 3: an AI planner with exact tools and no screenshots (OpenAI Responses API).

Speed and token habits (several borrowed from Freefall):
- the current UI list is attached to the task, so the model can act on [ids] at once
- it puts all its actions plus `done` in one reply; they run in order and stop at the first failure
- an element list is only re-sent after the UI changed or something failed, and only if it differs
  from the last one sent
- every executed step is recorded so a confirmed run can be replayed later with no model (recipes)
- the conversation is sent by this loop, not kept on the server (previous_response_id), so older
  bulky outputs can shrink: the newest page text and the newest UI list stay whole, older ones keep
  their first TRIM_KEEP chars, and only the latest turn's screenshot is sent again
"""

from __future__ import annotations

import json
import os
import re
import time

from saarthi import automation
from saarthi import overlay_client as fx
from saarthi.console import ConsoleIO
from saarthi.errors import API_RETRIES, API_TIMEOUT, FatalError
from saarthi.intents import place_of, progress
from saarthi.look import MAX_LOOKS, NO_LOOK_YET, NO_LOOKS_LEFT, look_output
from saarthi.tools import (
    BY_ELEMENT,
    PLANNER_PROMPT,
    QUIET,
    TERMINAL_APPS,
    TOOLS,
    UI_CHANGING,
    execute_tool,
    gate,
    label_for,
    read_only_call,
)

# Show me mode (modes.py): the person watches to learn how it's done.
SHOW_PROMPT = """

Show me mode: the person is watching to see how it's done. Work through the visible app: open_app (it comes
to the front), then press_menu, get_ui + press / fill, key, type_text. The cursor glides to each element
before you press it, so they can follow. Use scripts (run_applescript, the calendar tool's create, move or
delete) only to read, or after the UI route failed; then say so in tell_user ("The window didn't respond,
so I added it directly"). The result is already on screen: no reveal needed."""
SHOW_ME_REFUSAL = ("Not run: this is Show me mode, so do it in the app's own window where the person can follow "
                   "(open_app, press_menu, get_ui + press / fill, key, type_text). Scripts only read, or come "
                   "after a UI step failed (then tell_user why).")
_SCRIPT_CHANGES = re.compile(r"\b(make|set|delete|move|save|send|create|duplicate|close|quit|click|keystroke|"
                             r"add|remove|reply|forward)\b", re.I)
NO_HANDOVER_YET = ("Not handed over: use look first (one screenshot of the window, then click_at), and go back "
                   "to get_ui / read_text. use_screen only after looking didn't help.")
BUDGET_NOTE = ("{left} model calls left for this task. Finish now with done: put what you found so far in "
               "`answer` and say what's left in `summary`. If you're stuck on something you can't find, look "
               "once instead.")
BUDGET_WARN_AT = 3

# A task that asks for information: it isn't finished until it's answered (done's `answer`).
_WH = r"^(what|what's|whats|which|who|whose|when|where|why|how|is there|are there|do i have|did i|have i|has)\b"
_INFO = (r"\b(tell me|let me know|summari[sz]e|summary of|find out|check (?:if|whether)|read|list|look up|how many|"
         r"how much|what is|what are|did (?:he|she|they|i|we)|is there|are there|batao|bata do|kya hai|kitne|kitna)\b")
_QUESTION = re.compile(r"\?\s*$|" + _WH + "|" + _INFO + r"|\b(find|check)\b", re.I)
# "Can you switch that meeting to three?" is a request, not a question: a polite "can you ...?"
# around an action. Only its words decide (_WH, _INFO), not the question mark.
_REQUEST = re.compile(r"(?:^|[,.;:!]\s*)(?:(?:can|could|would|will)\s+(?:you|u)|please|kindly|pls)\b", re.I)
_ACTION_FIND = re.compile(r"^(?:find|check)\b.*\b(?:and|then)\s+(?:make|draft|send|create|add|open|move|reply|"
                          r"write|book|schedule|delete|put|set)\b", re.I)
NO_ANSWER_WARNING = "[planner] warning: the task asks for information, but the model finished without an answer"


def asks_for_information(task: str) -> bool:
    from saarthi.intents import VERBS
    from saarthi.rules import clean_command
    raw = " ".join((task or "").split())
    if not raw:
        return False
    t = clean_command(raw).rstrip("?.! ")
    info = bool(re.search(_WH, t, re.I) or re.search(_INFO, t, re.I))
    if _REQUEST.search(raw):
        # a request: a question only when what's asked for is information
        return info or (bool(re.match(r"^(?:find|check)\b", t, re.I)) and not _ACTION_FIND.match(t))
    if _ACTION_FIND.match(t):
        return False
    first = t.split()[0].lower() if t.split() else ""
    if not info and first in VERBS and first not in _INFO_VERBS:
        return False  # "open safari?": an order said with a rising voice
    return bool(_QUESTION.search(raw))


_INFO_VERBS = {"read", "list", "check", "find", "look", "count", "summarize", "search", "answer"}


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


TRIM_KEEP = 300          # chars an older bulky output keeps
TRIM_FROM = 600          # outputs shorter than this are never trimmed
TRIMMED = " … (trimmed; read again if needed)"
IMAGE_GONE = "(screenshot from an earlier look; not sent again)"
# what each tool's output is, for trimming: the newest of each kind stays whole
KIND = {"read_text": "read", "get_ui": "ui", "look": "image"}


def trim_history(history: list, kinds: dict, turn_start: int) -> list:
    """The conversation to send: items from the latest turn (index >= turn_start) and the newest
    page text and UI list stay whole; older bulky outputs keep their first TRIM_KEEP chars; older
    screenshots become a line of text. Never changes `history` itself."""
    newest = {}
    for i, k in kinds.items():
        if k in ("read", "ui") and i > newest.get(k, -1):
            newest[k] = i
    keep = set(newest.values())
    out = []
    for i, item in enumerate(history):
        k = kinds.get(i)
        if i >= turn_start or i in keep or not isinstance(item, dict):
            out.append(item)
            continue
        if k == "image":
            text = next((c["text"] for c in item["output"] if c.get("type") == "input_text"), "")
            out.append({**item, "output": IMAGE_GONE + " " + text[:TRIM_KEEP]})
            continue
        field = "output" if item.get("type") == "function_call_output" else "content"
        val = item.get(field)
        if isinstance(val, str) and len(val) > TRIM_FROM:
            out.append({**item, field: val[:TRIM_KEEP] + TRIMMED})
        else:
            out.append(item)
    return out


def ui_context(ax, limit: int = 60) -> str:
    """Compact element list of the app being worked on.
    Skips terminals/IDEs: that's where this agent runs, and it can hold secrets."""
    front = ax.frontmost()
    if front in TERMINAL_APPS:
        return f"(Frontmost app is {front}, the agent's own terminal; its UI is not shown. Open the target app first.)"
    try:
        return "Current UI (ids valid until the next UI list):\n" + ax.snapshot(None, None, limit=limit)
    except FatalError:
        raise  # a missing or stale permission: no route will work, say so
    except Exception as e:
        return f"(Could not read the UI: {e})"


def _out(call_id: str, text: str) -> dict:
    return {"type": "function_call_output", "call_id": call_id, "output": text}


FACT_TOOLS = {"open_app": "app", "open_url": "url", "press": "pressed", "fill": "filled", "press_menu": "menu",
              "find_files": "files", "run_applescript": "script"}


def _fact(name: str, a: dict, ax, out: str) -> str:
    """One short thing the task touched, for the conversation (memory only, never the log):
    an app, a URL, the label of what it pressed or filled. Never page text or email bodies."""
    kind = FACT_TOOLS.get(name)
    if kind == "app":
        return f"app {a.get('name') or a.get('app') or ''}".strip()
    if kind == "url":
        return f"opened {str(a.get('url') or '')[:100]}"
    if kind in ("pressed", "filled"):
        label = ax.label_of(int(a.get("id", -1))) if ax is not None else ""
        app = getattr(ax, "cache_app", "") or ""
        what = f"{kind} '{label}'" + (f" in {app}" if app else "")
        if kind == "filled" and a.get("text"):
            what += f" with '{str(a['text'])[:60]}'"
        return what if label else ""
    if kind == "menu":
        path = a.get("path") or a.get("menu") or ""
        return f"menu {' > '.join(path) if isinstance(path, list) else path} in {a.get('app') or ''}".strip()
    if kind == "files":
        first = [ln.strip() for ln in (out or "").splitlines() if ln.strip()][:3]
        return ("files: " + ", ".join(first))[:120] if first else ""
    if kind == "script":
        apps = automation.apps_in(a.get("script", ""))
        return f"scripted {', '.join(apps)}" if apps else ""
    return ""


def _now_line(now=None) -> str:
    import datetime as _dt
    n = now or _dt.datetime.now().astimezone()
    return f"Now: {n:%A %d %B %Y, %H:%M} ({n.tzname() or 'local time'})."


def _point_at(ax, i: int) -> None:
    """Show me mode: bring the element's app to the front and glide the cursor onto it first."""
    try:
        app = getattr(ax, "cache_app", "") or ""
        if app and ax.frontmost() != app:
            from saarthi.macos import open_app
            open_app(app)
            time.sleep(0.3)
        geo = ax.rect(i)
    except Exception:
        return
    if geo:
        x, y, w, h = geo
        fx.glide(x + w / 2, y + h / 2, min_secs=0.35, max_secs=0.9)
        time.sleep(0.25)


def _glide_to(ax, i: int) -> None:
    """Fast mode: glide the pointer onto the element it is about to press or fill, so you can see
    what it does. Only when that element's app is already in front (it never brings an app forward
    or points into a hidden window). No model call, no tokens: just the mouse. Off with
    SAARTHI_POINTER=0."""
    if not fx.ENABLED or os.environ.get("SAARTHI_POINTER", "1") == "0":
        return
    try:
        app = getattr(ax, "cache_app", "") or ""
        if app and ax.frontmost() != app:
            return
        geo = ax.rect(i)
    except Exception:
        return
    if geo:
        x, y, w, h = geo
        fx.glide(x + w / 2, y + h / 2)


def _changes_in_background(name: str, a: dict) -> bool:
    """A call that would change something without the person seeing the app do it."""
    if name == "calendar":
        return a.get("action") in ("create", "move", "delete")
    if name == "run_applescript":
        return bool(_SCRIPT_CHANGES.search(a.get("script", "")))
    return False


def run_planner(task: str, args, log, io=None, client=None, ax=None, looker=None,
                context: str = "") -> tuple[str, str, dict]:
    """Returns (outcome, final_text, stats).
    outcome: finished | escalate | max_steps | rejected
    stats["steps"]: executed steps, in the form recipes.py replays.
    stats["answer"]: what the task asked for (markdown), when it asked for information.
    context: the conversation so far and remembered facts (conversation.py, memory.py), sent
    before the task. stats["resolved"]: the task in full words when it leaned on that.
    stats["facts"]: a few things the task touched, for the conversation (not logged)."""
    if client is None:
        from openai import OpenAI
        client = OpenAI(timeout=API_TIMEOUT, max_retries=API_RETRIES)
    if ax is None:
        from saarthi.accessibility import AX
        ax = AX()
    if looker is None:
        from saarthi.look import Looker
        looker = Looker(getattr(args, "width", 1280) or 1280)
    io = io or ConsoleIO(args.auto)
    stats: dict = dict(model_calls=0, actions=0, model_secs=0.0, action_secs=0.0, input=0, output=0, failed=0, steps=[],
                       answer="", followup="", followup_task=None, warnings=[], tells=0, tell_only_turns=0,
                       looks=0, clicks_at=0, per_call_input=[], resolved="", facts=[], changed=None,
                       revealed=False, reveal=None, permission=None, script_calls=0,
                       done=[], read=[])  # for a handover to the screen route (handover_note)
    mode = getattr(args, "mode", "fast") or "fast"
    instructions = PLANNER_PROMPT + (SHOW_PROMPT if mode == "show" else "")

    last_ui = ui_context(ax)
    ui_note = (f"{_now_line()} Frontmost app: {ax.frontmost()}. Running apps: {', '.join(ax.running_apps())}.\n"
               f"{last_ui}")
    history: list = ([{"role": "user", "content": context}] if context else []) + [
        {"role": "user", "content": task}, {"role": "user", "content": ui_note}]
    kinds: dict[int, str] = {len(history) - 1: "ui"}
    turn_start = 0
    final = ""
    place = ax.frontmost()   # the app or site being worked in: a step elsewhere starts a new phase
    read_before = False

    for step in range(1, args.max_steps + 1):
        io.checkpoint()
        t0 = time.time()
        left = args.max_steps - step + 1
        if left == BUDGET_WARN_AT and args.max_steps > BUDGET_WARN_AT:
            history.append({"role": "user", "content": BUDGET_NOTE.format(left=left)})
        kw: dict = dict(model=args.model, instructions=instructions, tools=TOOLS,
                        input=trim_history(history, kinds, turn_start))
        if args.effort:
            kw["reasoning"] = {"effort": args.effort}
        resp = client.responses.create(**kw)
        dt = time.time() - t0
        stats["model_calls"] += 1
        stats["model_secs"] += dt
        if resp.usage:
            stats["input"] += resp.usage.input_tokens or 0
            stats["output"] += resp.usage.output_tokens or 0
            stats["per_call_input"].append(resp.usage.input_tokens or 0)
        history.extend(resp.output)  # the model's own items (reasoning, calls) go back as they came

        calls = [o for o in resp.output if o.type == "function_call"]
        if resp.output_text:
            final = resp.output_text.strip()
        io.say(f"  [ai {step}] {dt:.1f}s, {len(calls)} call(s)" + (f" — {final}" if final and not calls else ""))
        if not calls:
            return "finished", final, stats
        if all(c.name == "tell_user" for c in calls):
            stats["tell_only_turns"] += 1  # the prompt forbids it: it costs a whole extra model call

        outputs: list = []
        out_kinds: dict[int, str] = {}  # index in outputs -> KIND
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
                resolved = a.get("resolved_task")
                if isinstance(resolved, str) and resolved.strip() and context:
                    stats["resolved"] = " ".join(resolved.split())[:300]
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
            if c.name == "use_screen" and stats["looks"] == 0 and not getattr(args, "no_screen", False):
                # Fast and Show me look first: one screenshot costs a call; the screen route costs dozens.
                outputs.append(_out(c.call_id, NO_HANDOVER_YET))
                stats["warnings"].append("handover_before_look")
                continue
            if c.name == "use_screen":
                io.step(progress(c.name, a), "ok")
                io.say(f"    {label_for(c.name, a, ax)}")
                outputs.append(_out(c.call_id, "Handing over."))
                stop = ("escalate", f"{a.get('reason', '')}. Progress so far: {a.get('progress', '')}")
                continue

            if c.name == "look" and stats["looks"] >= MAX_LOOKS:
                outputs.append(_out(c.call_id, NO_LOOKS_LEFT))
                continue
            if c.name == "click_at" and looker.last is None:
                outputs.append(_out(c.call_id, f"ERROR: {NO_LOOK_YET}"))
                failed = True
                continue

            if mode == "show" and _changes_in_background(c.name, a) and not stats["failed"]:
                outputs.append(_out(c.call_id, SHOW_ME_REFUSAL))
                stats["warnings"].append("show_me_script_refused")
                failed = True   # the rest of this reply (often done) waits for the UI route
                continue

            label_of = ax.label_of if ax is not None else None
            shown = c.name not in NOT_A_STEP
            if args.dry_run and not read_only_call(c.name, a):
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
            image = None
            try:
                if mode == "show" and c.name in ("press", "fill"):
                    _point_at(ax, int(a.get("id", -1)))
                elif c.name in ("press", "fill") and not getattr(args, "dry_run", False):
                    _glide_to(ax, int(a.get("id", -1)))
                if c.name == "look":
                    ok, out, image = _look(looker, ax, a, log, stats)
                elif c.name == "click_at":
                    ok, out = _click_at(looker, a, log, stats)
                elif c.name == "calendar":
                    ok, out = _calendar(a, stats, getattr(args, "calendar", None))
                elif c.name == "reveal":
                    ok, out = _reveal(a, stats, getattr(args, "calendar", None))
                elif c.name == "run_applescript":
                    ok, out = _applescript(a, ax, io, stats)
                else:
                    ok, out = execute_tool(c.name, a, ax)
            except FatalError:
                raise  # e.g. Accessibility permission lost: the model can't fix that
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
            if ok and c.name not in QUIET and not read_only_call(c.name, a):
                stats["done"].append(progress(c.name, a, label_of))
            if ok and c.name == "run_shell" and out.strip():
                stats["read"].append(out[:3000])
            if ok and c.name in RECORDED:
                stats["steps"].append(dict(tool=c.name, args=a, **({"target": target} if target else {})))
            if ok and c.name in FACT_TOOLS:
                f = _fact(c.name, a, ax, out)
                if f and f not in stats["facts"]:
                    stats["facts"].append(f)
            if ok and c.name in ("calendar", "reveal") and stats["reveal"]:
                from saarthi.reveal import describe as describe_target
                f = ("made in " if c.name == "calendar" and stats["changed"] else "shown: ") + \
                    describe_target(stats["reveal"])
                if f not in stats["facts"]:
                    stats["facts"].append(f)
            log.action(route="planner", step=step, action=c.name, input=a, ok=ok, output=out[:300],
                       secs=round(secs, 3))
            if c.name in KIND and ok:
                out_kinds[len(outputs)] = KIND[c.name]
            outputs.append(_out(c.call_id, image if image is not None else (out if ok else f"ERROR: {out}")))
            if not ok:
                failed = True
                stats["failed"] += 1

        if stop:
            return stop[0], stop[1], stats
        # re-attach the UI so the next reply can act on [ids] without a get_ui round trip,
        # but don't spend tokens re-sending a list the model already has
        if ui_changed or failed:
            ui = ui_context(ax)
            if ui != last_ui:
                out_kinds[len(outputs)] = "ui"
            outputs.append({"role": "user", "content": UI_UNCHANGED if ui == last_ui else ui})
            last_ui = ui
        turn_start = len(history)
        for j, k in out_kinds.items():
            kinds[turn_start + j] = k
        history.extend(outputs)

    return "max_steps", final, stats


HANDOVER_READ_CHARS = 4000


def handover_note(stats: dict, text: str = "") -> str:
    """What the planner already did and read, for the screen route that takes over, so it carries
    on from the current screen instead of starting over (and uses text the planner read, like a
    file with the exact words to paste, instead of making its own up)."""
    parts = []
    if text:
        parts.append(f"Note from the previous attempt: {text}")
    done = list(dict.fromkeys(stats.get("done") or []))  # repeats once
    if done:
        parts.append("Already done, don't redo: " + "; ".join(done[-25:]) + ".")
    read, left = [], HANDOVER_READ_CHARS
    for r in stats.get("read") or []:
        if left <= 0:
            break
        read.append(r[:left])
        left -= len(read[-1])
    if read:
        parts.append("What it read (use these exact words where the task needs them):\n" + "\n---\n".join(read))
    if done:
        parts.append("The screen is where the previous attempt left off: continue from there.")
    return "\n\n".join(parts)


def _calendar(a: dict, stats: dict, cal=None) -> tuple[bool, str]:
    from saarthi import calendar_kit
    ok, out, event = calendar_kit.run(a, cal)
    if ok and a.get("action") in ("create", "move", "delete"):
        stats["not_replayable"] = True   # a replay would add the event at the old date again
    if ok and event is not None:
        target = {"kind": "event", "app": "Calendar", "event": event}
        stats["reveal"] = target
        if a.get("action") in ("create", "move"):
            stats["changed"], stats["revealed"] = target, False
            stats["calendar_line"] = calendar_kit.result_line(a["action"], event)
        elif a.get("action") == "show":
            stats["revealed"] = True
    return ok, out


def _reveal(a: dict, stats: dict, cal=None) -> tuple[bool, str]:
    from saarthi import reveal
    target = reveal.target_from_tool(a)
    if target is None:
        return False, "reveal needs what and target (or app for what 'app')"
    if target["kind"] == "event" and stats.get("reveal") and stats["reveal"].get("event", {}).get("id") == target.get("event_id"):
        target = stats["reveal"]   # the event the calendar tool just made: no lookup needed
    ok, out = reveal.show(target, calendar=cal)
    if ok:
        stats["reveal"], stats["revealed"] = target, True
    return ok, out


def _applescript(a: dict, ax, io, stats: dict) -> tuple[bool, str]:
    """run_applescript, with Automation handled: a prompt about to show is announced (the phone can
    offer Screen control), and a refusal (-1743) names the app and tells the model to change route."""
    script = a.get("script", "")
    stats["script_calls"] += 1
    for app in automation.apps_in(script):
        if automation.state(app) == "ask":
            stats["permission"] = {"app": app, "state": "asking"}
            if hasattr(io, "permission"):
                io.permission(app, "asking")
            break
    ok, out = execute_tool("run_applescript", a, ax)
    app = None if ok else automation.denied_app(script, out)
    if app:
        stats["permission"] = {"app": app, "state": "denied"}
        if hasattr(io, "permission"):
            io.permission(app, "denied")
        io.say(f"    [automation] {automation.person_message(app)}")
        return False, automation.denied_message(app)
    if ok and stats.get("permission", {}) and stats["permission"].get("state") == "asking":
        stats["permission"] = None   # they allowed it on the Mac
    return ok, out


def _look(looker, ax, a: dict, log, stats: dict) -> tuple[bool, str, list | None]:
    """One screenshot of the front window, for the model to see. (ok, log text, output items)."""
    from saarthi.errors import screen_permission_help, screen_recording_allowed
    if not screen_recording_allowed():
        return False, screen_permission_help(), None
    shot = looker.take(ax, a.get("app"))
    stats["looks"] += 1
    if hasattr(log, "screenshot"):
        log.screenshot(shot.b64)   # counted in summary.json's `screenshots` and the receipt
    w, h = shot.size
    return True, f"looked at {shot.app} ({w}x{h})", look_output(shot, str(a.get("question") or ""),
                                                               MAX_LOOKS - stats["looks"])


def _click_at(looker, a: dict, log, stats: dict) -> tuple[bool, str]:
    x, y = int(a["x"]), int(a["y"])
    if hasattr(log, "mark"):
        log.mark("click_at", {"coordinate": [x, y]})  # drawn on the saved look
    px, py = looker.click(x, y)
    stats["clicks_at"] += 1
    return True, f"clicked ({x}, {y}) in the screenshot = screen point ({px:.0f}, {py:.0f})"
