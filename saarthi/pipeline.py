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
    return not stats.get("clicks_at")


class Plan:
    """How a task will run, decided before any route, with no model call (conversation.py).
    rule: a rule to run instead of matching (again / a little more / undo); task: what to run
    (a "yes" becomes the offered task); resolved: what it meant, for summary.json and the app;
    skip_rules: it leans on the conversation, so it goes to the planner with context."""

    def __init__(self, task: str):
        self.task, self.rule, self.resolved, self.skip_rules, self.referential = task, None, "", False, False


def plan_task(task: str, conv) -> Plan:
    from saarthi.conversation import adjustment, is_yes, referential
    plan = Plan(task)
    last = conv.last() if conv is not None else None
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
    plan = plan_task(task, getattr(args, "conversation", None))
    if plan.rule is not None:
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
    started = time.time()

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
            summary.update(task=task, model_calls=0, actions=0, wall_secs=round(time.time() - started, 2))
            if conv is not None:
                from saarthi.conversation import turn_from_summary
                conv.add(turn_from_summary(task, {**summary, "answer": ""}, via=getattr(args, "via", "")))
            return summary

    plan = plan_task(task, conv)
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
    if plan.resolved and not summary.get("resolved_task"):
        summary["resolved_task"] = plan.resolved
    if hasattr(io, "resolved") and summary.get("resolved_task") and summary["resolved_task"] != plan.resolved:
        io.resolved(summary["resolved_task"])
    if conv is not None and summary.get("outcome") != "dry-run":
        from saarthi.conversation import turn_from_summary
        conv.add(turn_from_summary(task, summary, summary.get("memo"), via=getattr(args, "via", "")))
    return summary


def _route(plan: Plan, args, io, context: str, started: float) -> dict:
    """The routes, cheapest first: rules, recipes, planner, screen."""
    from saarthi.recipes import RecipeBook, replay
    task = plan.task
    book = RecipeBook(args.runs_dir / "recipes.json")
    use_ai_routes = not args.screen_only
    # a task that leans on the conversation is never saved as a recipe: "do it" means something new each time
    resolved = plan.resolved

    if screen_locked():
        io.say("[mac] the screen is locked: clicks, typing and screenshots won't reach apps. "
               "Rules, shell and AppleScript may still work; the screen route is off for this task.")
        args.no_screen = True

    # 1. rules ------------------------------------------------------------- #
    if use_ai_routes and not args.no_rules and not plan.skip_rules:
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
                               screenshots=0, say=rule.spoken(ok, msg))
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

    if not args.dry_run:
        from saarthi.keyboard import require_accessibility
        require_accessibility()
    ax = None
    if use_ai_routes:
        from saarthi.accessibility import AX
        ax = AX()

    # 2. recipes ----------------------------------------------------------- #
    note = ""
    steps = None if (args.screen_only or args.no_recipes or plan.skip_rules) else book.get(task)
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
        if args.dry_run:
            _say_answer(io, stats.get("answer", ""))
            io.say("[dry-run] nothing was changed; not recorded.")
            log.close()
            return dict(task=task, route="planner", outcome="dry-run", final_text=text,
                        answer=stats.get("answer", ""), wall_secs=round(time.time() - started, 1),
                        model_calls=stats.get("model_calls", 0), actions=stats.get("actions", 0), screenshots=0)

    # 4. screen ------------------------------------------------------------ #
    screen_stats: dict = {}
    if outcome in ("escalate", "max_steps") and not args.no_screen and not args.dry_run:
        what = stats.get("resolved") or task
        if context and not stats.get("resolved"):
            what = f"{context}\n\nTask: {task}"
        handoff = what if not use_ai_routes else \
            f"{what}\n\nNote from a previous attempt without the screen: {text}"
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
    summary = dict(task=task, route=route,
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
    if stats.get("warnings"):
        summary["warnings"] = stats["warnings"]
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
    summary["memo"] = {"facts": stats.get("facts") or []}  # after the log: memory only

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

