"""The route chain shared by the terminal and the remote server:
rules -> recipes -> planner -> screen, cheapest first."""

from __future__ import annotations

import time

from saarthi.errors import friendly, screen_permission_help, screen_recording_allowed
from saarthi.macos import screen_locked
from saarthi.runlog import RunLog, record


def _stats_line(stats: dict) -> str:
    return (f"{stats.get('model_calls', 0)} model call(s), model {stats.get('model_secs', 0):.1f}s, "
            f"actions {stats.get('action_secs', 0):.1f}s, tokens in/out "
            f"{stats.get('input', 0)}/{stats.get('output', 0)}")


def _say_answer(io, answer: str) -> None:
    if answer:
        io.say("\nAnswer:\n" + answer)


def _verdict(args, io) -> str:
    """Ask "did it work?" only with --review; otherwise don't interrupt."""
    return io.ask_verdict() if getattr(args, "review", False) else ""


def replayable(stats: dict) -> bool:
    """A recipe replays steps by element name. A click at a point of a screenshot can't be
    replayed safely (the window moves), so a run that used click_at isn't saved."""
    return not stats.get("clicks_at") and not stats.get("not_replayable")


class Plan:
    """How a task will run, decided before any route, with no model call (conversation.py).
    rule: a rule to run instead of matching (again / a little more / undo); task: what to run
    (a "yes" becomes the offered task); resolved: what it meant, for summary.json and the app;
    skip_rules: it leans on the conversation, so it goes to the planner with context.
    reveal: show the last result again, where it was made ("show it to me"; choices.py).
    ask: a question to ask instead of running ("Apple Calendar or Google Calendar?").
    remember: a fact to keep (the answer to that question)."""

    def __init__(self, task: str):
        self.task, self.rule, self.resolved, self.skip_rules, self.referential = task, None, "", False, False
        self.reveal: dict | None = None
        self.ask: dict | None = None
        self.remember = ""


def plan_task(task: str, conv, memory=None) -> Plan:
    from saarthi import choices
    from saarthi.conversation import adjustment, is_yes, referential
    plan = Plan(task)
    last = conv.last() if conv is not None else None
    if last is not None and last.choice and last.choice.get("kind") == "calendar":
        which = choices.calendar_answer(task)
        if which:
            plan.task = plan.resolved = choices.with_calendar(last.choice["task"], which)
            plan.remember = choices.FACTS[which]
            return plan
    if last is not None and choices.wants_to_see(task, last.reveal):
        plan.reveal = last.reveal
        plan.referential = True
        plan.resolved = f"Show it in {last.reveal.get('app') or 'the same app'}"
        return plan
    if choices.needs_calendar_choice(task, memory, conv):
        plan.ask = {"kind": "calendar", "task": task, "question": choices.CALENDAR_QUESTION}
        return plan
    if last is None or not referential(task):
        return plan
    plan.referential = True
    how = adjustment(task)
    if how and last.rule_action:
        from saarthi.rules import adjust
        rule = adjust(last.rule_action, how)
        if rule is not None:
            plan.rule, plan.resolved = rule, rule.label
            return plan
    if is_yes(task) and last.offer_task:
        plan.task = plan.resolved = last.offer_task  # stands on its own: the usual routes, rules first
        return plan
    plan.skip_rules = True
    return plan


def modes_task(task: str, args) -> str:
    """The task without a mode phrase ("... on screen"): what the routes see."""
    from saarthi.modes import override
    return override(task)[1]


def quick_route(task: str, args) -> str | None:
    """"rules" or "recipe" when the task will most likely finish in about a second with no AI,
    so there's no point saying "On it." first. None: it goes to the AI."""
    if getattr(args, "screen_only", False):
        return None
    from saarthi.conversation import is_new_conversation
    if getattr(args, "conversation", None) is not None and is_new_conversation(task):
        return "conversation"
    if getattr(args, "memory", None) is not None:
        from saarthi.memory import parse
        if parse(task):
            return "memory"
    plan = plan_task(modes_task(task, args), getattr(args, "conversation", None), getattr(args, "memory", None))
    if plan.ask is not None:
        return "conversation"
    if plan.rule is not None or plan.reveal is not None:
        return "rules"
    if plan.skip_rules:
        return None
    task = plan.task
    if not getattr(args, "no_rules", False):
        from saarthi.rules import match_rule
        if match_rule(task) is not None:
            return "rules"
    if not getattr(args, "no_recipes", False) and getattr(args, "runs_dir", None) is not None:
        from saarthi.recipes import RecipeBook
        if RecipeBook(args.runs_dir / "recipes.json").get(task):
            return "recipe"
    return None


def run_task(task: str, args, io) -> dict:
    """Run one task through the routes, cheapest first. Used by the terminal and by the
    remote server alike; `io` decides where messages and approvals go.
    Returns a summary dict (route, outcome, final_text, verdict, ...).

    args.conversation (conversation.Conversation, optional): the recent turns. A task that leans
    on them is resolved first (plan_task), the planner gets them as a note before the task, and
    the finished task is added as a turn. args.memory (memory.Memory, optional): "remember ..."
    commands, and remembered facts for the planner. summary["memo"] holds what the turn keeps in
    memory only (facts, the rule's action); it is added after the run log is written."""
    conv = getattr(args, "conversation", None)
    mem = getattr(args, "memory", None)
    io.trust = bool(getattr(args, "trust", False))  # "allow risky steps": tools.gate reads it
    started = time.time()
    from saarthi import modes
    asked = task
    base = "screen" if getattr(args, "screen_only", False) else getattr(args, "mode", None)
    mode, task, source = modes.resolve(task, base)
    args.mode = mode
    if source == "task" or mode != modes.DEFAULT:
        io.say(f"[mode] {modes.NAMES[mode]}" + (" (asked for in the task)" if source == "task" else ""))
    if hasattr(io, "mode"):
        io.mode(mode, source)

    from saarthi.conversation import is_new_conversation
    if conv is not None and is_new_conversation(task):
        conv.clear("asked")
        io.say("[conversation] cleared: earlier tasks won't be used for follow-ups")
        return dict(task=task, route="conversation", outcome="finished", final_text="Started a new conversation.",
                    answer="", model_calls=0, actions=0, wall_secs=0, say="Okay, fresh start.")
    if mem is not None:
        from saarthi.memory import handle
        summary = handle(task, mem)
        if summary is not None:
            io.say(f"[memory] {summary['final_text']}")
            summary.update(task=task, model_calls=0, actions=0, wall_secs=round(time.time() - started, 2), mode=mode)
            if conv is not None:
                from saarthi.conversation import turn_from_summary
                conv.add(turn_from_summary(task, {**summary, "answer": ""}, via=getattr(args, "via", "")))
            return summary

    plan = plan_task(task, conv, mem)
    if plan.remember and mem is not None:
        ok, msg = mem.add(plan.remember)
        io.say(f"[memory] {msg}")
    if plan.ask is not None:
        q = plan.ask["question"]
        io.say(f"[conversation] asking first: {q}")
        summary = dict(task=task, route="conversation", outcome="finished", final_text=q, answer="",
                       model_calls=0, actions=0, wall_secs=round(time.time() - started, 2), say=q, mode=mode,
                       followup=q, followup_task=None, clarify=True)
        conv.add(_turn(asked, summary, {"choice": {"kind": plan.ask["kind"], "task": plan.ask["task"]}}, args))
        return summary
    if plan.resolved:
        io.say(f"[conversation] {task!r} -> {plan.resolved!r}")
        if hasattr(io, "resolved"):
            io.resolved(plan.resolved)
    context = ""
    if conv is not None and not plan.rule:
        context = conv.block()
    if mem is not None:
        facts = mem.block(plan.task)
        context = f"{facts}\n\n{context}".strip() if facts else context
    summary = _route(plan, args, io, context, started)
    summary.setdefault("mode", mode)
    if plan.resolved and not summary.get("resolved_task"):
        summary["resolved_task"] = plan.resolved
    if hasattr(io, "resolved") and summary.get("resolved_task") and summary["resolved_task"] != plan.resolved:
        io.resolved(summary["resolved_task"])
    if conv is not None and summary.get("outcome") != "dry-run":
        conv.add(_turn(asked, summary, summary.get("memo"), args))
    return summary


def _turn(said: str, summary: dict, memo: dict | None, args):
    from saarthi.conversation import turn_from_summary
    return turn_from_summary(said, summary, memo, via=getattr(args, "via", ""))


def _show_again(plan: Plan, args, io, started: float) -> dict:
    """"Show it to me": the last result, where it was made. No AI."""
    from saarthi import reveal
    target = plan.reveal or {}
    app = target.get("app") or "the app"
    if args.dry_run:
        io.say(f"[reveal] [dry-run] would show it in {app}  (no AI)")
        return dict(task=plan.task, route="reveal", outcome="dry-run", final_text=f"Show it in {app}")
    n = io.step(f"Showing it in {app}", app=app)
    try:
        ok, msg = reveal.show(target, calendar=getattr(args, "calendar", None))
    except Exception as e:
        ok, msg = False, f"{type(e).__name__}: {e}"
    io.step(f"Showing it in {app}", "ok" if ok else "fail", n)
    wall = round(time.time() - started, 2)
    io.say(f"[reveal] {'done' if ok else 'failed'}: {msg}  (no AI)")
    summary = dict(task=plan.task, route="reveal", model="-", effort="-", width="-",
                   outcome="finished" if ok else "error", verdict="y" if ok else "n", model_calls=0, actions=1,
                   wall_secs=wall, model_secs=0, usage=dict(input=0, output=0), cost_usd=0,
                   final_text="Here it is." if ok else msg, answer="", screenshots=0,
                   say="Here it is." if ok else msg, resolved_task=plan.resolved, mode=args.mode)
    record(args.runs_dir, summary)
    summary["memo"] = {"reveal": target, "facts": [f"shown: {reveal.describe(target)}"]}
    return summary


def screen_control_problem() -> tuple[str, str] | None:
    """Screen control needs Screen Recording and Accessibility, nothing else. (what's missing in plain
    words, the System Settings pane), or None when both are there. No silent fallback to Fast."""
    from saarthi.automation import ACCESSIBILITY_PANE, SCREEN_PANE
    from saarthi.errors import accessibility_help
    from saarthi.keyboard import accessibility_works
    if not screen_recording_allowed():
        return screen_permission_help(), SCREEN_PANE
    if not accessibility_works():
        return accessibility_help(), ACCESSIBILITY_PANE
    return None


def _reveal_change(stats: dict, args, io) -> None:
    """Fast mode: something changed in the background and the planner didn't show it: show it in the
    app where it was made (the event in Calendar), never a different service."""
    target = stats.get("changed")
    if not target or stats.get("revealed") or getattr(args, "mode", "fast") != "fast":
        return
    from saarthi import reveal
    app = target.get("app") or "the app"
    n = io.step(f"Showing it in {app}", app=app)
    try:
        ok, msg = reveal.show(target, calendar=getattr(args, "calendar", None))
    except Exception as e:
        ok, msg = False, f"{type(e).__name__}: {e}"
    io.step(f"Showing it in {app}", "ok" if ok else "fail", n)
    io.say(f"[reveal] {msg}")
    if ok:
        stats["revealed"], stats["reveal"] = True, target


def _route(plan: Plan, args, io, context: str, started: float) -> dict:
    """The routes, cheapest first: rules, recipes, planner, screen."""
    from saarthi.recipes import RecipeBook, replay
    task = plan.task
    book = RecipeBook(args.runs_dir / "recipes.json")
    mode = getattr(args, "mode", "fast") or "fast"
    # Screen control: shortcut rules stay instant; everything else goes straight to the screen route.
    use_ai_routes = mode != "screen"
    # a task that leans on the conversation is never saved as a recipe: "do it" means something new each time
    resolved = plan.resolved

    if screen_locked():
        io.say("[mac] the screen is locked: clicks, typing and screenshots won't reach apps. "
               "Rules, shell and AppleScript may still work; the screen route is off for this task.")
        args.no_screen = True

    if plan.reveal is not None:
        return _show_again(plan, args, io, started)

    # 1. rules ------------------------------------------------------------- #
    if not getattr(args, "screen_only", False) and not args.no_rules and not plan.skip_rules:
        from saarthi.rules import match_rule
        rule = plan.rule or match_rule(task)
        if rule is not None:
            if args.dry_run:
                io.say(f"[rules] [dry-run] would {rule.label}  (no AI)")
                return dict(task=task, route="rules", outcome="dry-run", final_text=rule.label)
            from saarthi.intents import progressive
            step_text = progressive(rule.label[:1].upper() + rule.label[1:])
            n = io.step(step_text)
            ok, msg = rule.run()
            io.step(step_text, "ok" if ok else "fail", n)
            ms = (time.time() - started) * 1000
            io.say(f"[rules] {'done' if ok else 'failed'}: {msg}  ({ms:.0f} ms, no AI)")
            if ok or not rule.fallthrough_on_fail:
                summary = dict(task=task, route="rules", model="-", effort="-", width="-",
                               outcome="finished" if ok else "error", verdict="y" if ok else "n",
                               model_calls=0, actions=1, wall_secs=round(ms / 1000, 2), model_secs=0,
                               usage=dict(input=0, output=0), cost_usd=0, final_text=msg, answer="",
                               screenshots=0, say=rule.spoken(ok, msg), mode=mode)
                if resolved:
                    summary["resolved_task"] = resolved
                from saarthi.narrator import WHATS_NEXT
                from saarthi.rules import asked_for_several
                if ok and asked_for_several(task):  # "a few things", and this was one: don't just go quiet
                    summary.update(followup=WHATS_NEXT, followup_task=None)
                record(args.runs_dir, summary)
                summary["memo"] = {"rule_action": rule.action if ok else None}  # after the log: memory only
                return summary
            io.say("[rules] falling through to the AI")

    if mode == "screen" and args.dry_run:
        io.say("[screen control] [dry-run] would do this with screenshots and the mouse; nothing was changed")
        return dict(task=task, route="screen", outcome="dry-run", mode=mode,
                    final_text="Screen control would do this with screenshots and the mouse.")
    if mode == "screen":
        problem = screen_control_problem()
        if problem is not None:
            text, pane = problem
            io.say(f"[screen control] {text}")
            summary = dict(task=task, route="screen", outcome="error", final_text=text, answer="", mode=mode,
                           model_calls=0, actions=0, wall_secs=round(time.time() - started, 1), screenshots=0,
                           settings_pane=pane)
            record(args.runs_dir, summary)
            return summary
    if not args.dry_run:
        from saarthi.keyboard import require_accessibility
        require_accessibility()
    ax = None
    if use_ai_routes:
        from saarthi.accessibility import AX
        ax = AX()

    # 2. recipes ----------------------------------------------------------- #
    note = ""
    steps = None if (not use_ai_routes or args.no_recipes or plan.skip_rules) else book.get(task)
    if steps:
        io.say(f"[recipe] replaying {len(steps)} saved step(s), no AI" + ("  (DRY RUN)" if args.dry_run else ""))
        log = RunLog(args.runs_dir, task, "recipe")
        try:
            outcome, msg = replay(steps, io, ax, log, dry_run=args.dry_run)
        except KeyboardInterrupt:
            outcome, msg = "aborted", ""
        wall = time.time() - started
        io.say(f"[recipe] {outcome}: {msg}  ({wall:.1f}s)")
        if args.dry_run:
            return dict(task=task, route="recipe", outcome="dry-run", final_text=msg)
        if outcome == "failed":
            book.forget(task)  # stale: the AI will make a fresh one
            note = f"\n\n(A saved recipe for this task failed at {msg}. The app may have changed.)"
            io.say("[recipe] deleted the stale recipe; asking the AI instead")
        else:
            summary = dict(task=task, route="recipe", model="-", effort="-", width="-", outcome=outcome,
                           model_calls=0, actions=len(steps), wall_secs=round(wall, 1), model_secs=0,
                           usage=dict(input=0, output=0), cost_usd=0, final_text=msg, answer="", screenshots=0)
            summary["verdict"] = _verdict(args, io) if outcome == "finished" else "n"
            if summary["verdict"] == "n" and outcome == "finished":
                book.forget(task)
                io.say("[recipe] deleted; next time the AI will plan it again")
            log.finish(summary)
            return summary

    # 3. planner ----------------------------------------------------------- #
    route, stats, text, outcome = "screen", {}, "", "escalate"
    log = RunLog(args.runs_dir, task, args.model)
    if hasattr(io, "frame"):
        log.on_frame = io.frame   # annotated screenshots (looks and the screen route) reach the phone
    if use_ai_routes:
        from saarthi.planner import run_planner
        route = "planner"
        io.say(f"[planner] {args.model} (effort {args.effort}); logging to {log.dir}"
               + ("  (DRY RUN)" if args.dry_run else ""))
        try:
            outcome, text, stats = run_planner(task + note, args, log, io=io, ax=ax, context=context)
        except KeyboardInterrupt:
            outcome, text, stats = "aborted", "", {}
            io.say("\nAborted.")
        except Exception as e:  # API errors etc.: the screen route would fail the same way
            outcome, text, stats = "error", friendly(e, args.model), {}
            io.say(f"[planner] error: {text}")
        io.say(f"[planner] {outcome} in {time.time() - started:.1f}s: {_stats_line(stats)}")
        if outcome == "finished" and not args.dry_run:
            _reveal_change(stats, args, io)
        if args.dry_run:
            _say_answer(io, stats.get("answer", ""))
            io.say("[dry-run] nothing was changed; not recorded.")
            log.close()
            return dict(task=task, route="planner", outcome="dry-run", final_text=text,
                        answer=stats.get("answer", ""), wall_secs=round(time.time() - started, 1),
                        model_calls=stats.get("model_calls", 0), actions=stats.get("actions", 0), screenshots=0)

    # 4. screen ------------------------------------------------------------ #
    # The planner hands over only after it looked (planner.NO_HANDOVER_YET). Running out of steps
    # without a look means a long task, not one that needs the screen: it ends with what it found.
    screen_stats: dict = {}
    handover = outcome == "escalate" or (outcome == "max_steps" and stats.get("looks"))
    if not use_ai_routes:
        handover = True
    if handover and not args.no_screen and not args.dry_run:
        what = stats.get("resolved") or task
        if context and not stats.get("resolved"):
            what = f"{context}\n\nTask: {task}"
        from saarthi.planner import handover_note
        note = handover_note(stats, text) if use_ai_routes else ""
        handoff = f"{what}\n\n{note}" if note else what
        if use_ai_routes:
            io.say(f"[screen] handing over: {text}")
            route = "planner->screen"
        if args.screen == "claude":
            from saarthi.screen_claude import run_screen_claude as run_screen
        else:
            from saarthi.screen_openai import run_screen_openai as run_screen
        screen_model = args.claude_model if args.screen == "claude" else args.model
        if not screen_recording_allowed():
            outcome, text = "error", screen_permission_help()
            io.say(f"[screen] {text}")
        else:
            n = io.step("Working on the screen with screenshots", phase=True, long_step=True)  # shown, not said
            try:
                outcome, text, screen_stats = run_screen(handoff, args, log, io)
            except KeyboardInterrupt:
                outcome, text = "aborted", ""
                io.say("\nAborted.")
            except Exception as e:
                outcome, text = "error", friendly(e, screen_model)
                io.say(f"[screen] error: {text}")
            io.step("Working on the screen with screenshots", "ok" if outcome == "finished" else "fail", n)
            io.say(f"[screen] {outcome}: {_stats_line(screen_stats)}")

    # summary -------------------------------------------------------------- #
    wall = time.time() - started

    def total(k: str) -> float:
        return (stats.get(k) or 0) + (screen_stats.get(k) or 0)

    screen_model = args.claude_model if args.screen == "claude" else args.model
    from saarthi.modes import receipt
    summary = dict(task=task, route=route, mode=mode,
                   model=args.model if route == "planner" else screen_model,
                   effort=args.effort if route == "planner" else (args.screen_effort or "-"),
                   width=args.width if "screen" in route else "-",
                   outcome=outcome, final_text=text, wall_secs=round(wall, 1),
                   model_calls=int(total("model_calls")), actions=int(total("actions")),
                   model_secs=round(total("model_secs"), 1),
                   usage=dict(input=int(total("input")), output=int(total("output"))),
                   cost_usd=screen_stats.get("cost_usd"),
                   # what the task asked for, when it asked for information (the planner's done.answer)
                   answer=stats.get("answer", "") if outcome == "finished" else "",
                   screenshots=log.screenshots)
    if outcome == "finished" and route == "planner" and stats.get("followup"):
        summary.update(followup=stats["followup"], followup_task=stats.get("followup_task"))
        # a follow-up that couldn't be resolved: nothing done, one question with the likely meaning
        if plan.referential and not stats.get("actions") and stats.get("followup_task"):
            summary["clarify"] = True
    summary["receipt"] = receipt(mode, summary["actions"], wall)
    # A calendar change and nothing else: the reply is the change itself ("Added — 12:00 today.").
    if outcome == "finished" and route == "planner" and stats.get("calendar_line") and not summary["answer"] \
            and not stats.get("steps"):
        summary["final_text"] = summary["say"] = stats["calendar_line"]
    if stats.get("warnings"):
        summary["warnings"] = stats["warnings"]
    if stats.get("permission"):
        from saarthi.automation import AUTOMATION_PANE
        summary["permission"] = {**stats["permission"], "pane": AUTOMATION_PANE}
    if stats.get("script_calls"):
        summary["applescript_calls"] = stats["script_calls"]
    if stats.get("resolved") or resolved:
        summary["resolved_task"] = stats.get("resolved") or resolved
    if context:  # the conversation note's size, for the cost report (sent with every planner call)
        from saarthi.conversation import tokens
        summary["context_tokens"] = tokens(context)
    _say_answer(io, summary["answer"])
    io.say(f"\n--- {route}: {outcome} in {wall:.0f}s, {summary['model_calls']} model call(s), "
           f"{summary['actions']} action(s) ---")
    summary["verdict"] = _verdict(args, io) if outcome == "finished" else ""
    log.finish(summary)
    io.say(f"Saved run to {log.dir}")
    summary["memo"] = {"facts": stats.get("facts") or [], "reveal": stats.get("reveal")}  # after the log: memory only

    # Without --review, a run the planner finished becomes a recipe straight away. A recipe that
    # stops working deletes itself on the next try, and --forget removes one by hand.
    confirmed = summary["verdict"] == "y" if getattr(args, "review", False) else True
    # A run that answered a question isn't saved: replaying its steps can't answer it again.
    if (confirmed and route == "planner" and outcome == "finished" and replayable(stats)
            and stats.get("steps") and not args.no_recipes and not summary["answer"]
            and not plan.referential and not summary.get("resolved_task")):
        book.save(task, stats["steps"])
        io.say(f"Saved as a recipe ({len(stats['steps'])} steps): the same task will replay with no AI. "
               f"Undo: saarthi --forget {task!r}")
    return summary

