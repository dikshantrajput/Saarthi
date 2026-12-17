"""Short-term conversation memory: what was said and done in the last few tasks, so follow-ups
("do it for me", "reply to the second one", "a little more", "yes") work.

One Conversation lives in the engine (on the Runner), shared by every way in: the Mac popover,
push to talk, live voice and the phone. Each finished task adds one compact Turn: the words as
said, the task they resolved to, the route and outcome, the answer (trimmed), a follow-up offer,
a few facts from the tool calls, and the last shortcut-rule action (for "again", "a little more",
"undo").

Lifetime: the last MAX_TURNS turns, gone after IDLE_SECS without a task, and cleared by "new
conversation" / "forget that" / "start over" or a button. Held in memory only: nothing here is
ever written to disk (the run logs are separate and unchanged).

Routing (pipeline.run_task):
- a command that stands on its own goes to the rules and recipes first, as before
- referential(task) is a regex, no model call. "again" / "a little more/less" / "undo" resolve
  against the last turn's rule action (rules.adjust), with no model; "yes" accepts the last offer;
  everything else referential skips the rules and goes to the planner, with block() before the task
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field

MAX_TURNS = 6
IDLE_SECS = 30 * 60
ANSWER_CHARS = 600       # an answer kept for follow-ups ("reply to the second one")
FINAL_CHARS = 200
MAX_FACTS = 8
FACT_CHARS = 120
BLOCK_CHARS = 6000       # about 1500 tokens: the most the planner gets, newest turns kept first
CHARS_PER_TOKEN = 4      # rough, for the cost report


@dataclass
class Turn:
    said: str                         # the task as the person said it
    resolved: str = ""                # what it meant, when it leaned on the conversation
    route: str = ""
    outcome: str = ""
    final_text: str = ""
    answer: str = ""                  # trimmed to ANSWER_CHARS
    followup: str = ""                # an offer or fact said after the result
    offer_task: str = ""              # what "yes" runs
    facts: list[str] = field(default_factory=list)  # app, page, items acted on (from tool calls)
    rule_action: dict | None = None   # the shortcut rule's action, for again / more / less / undo
    via: str = ""
    ts: float = 0.0
    reveal: dict | None = None        # where the result is (reveal.py): "show it to me" opens that again
    choice: dict | None = None        # a question asked instead of running: {"kind": "calendar", "task"}
    mode: str = ""                    # fast | show | screen (modes.py)

    def public(self) -> dict:
        """For the Mac app and the phone: the thread."""
        d = asdict(self)
        for k in ("rule_action", "facts", "reveal", "choice"):
            d.pop(k, None)
        return d


def _trim(text, n: int) -> str:
    s = " ".join(str(text or "").split()) if n <= FINAL_CHARS else str(text or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def turn_from_summary(said: str, summary: dict, memo: dict | None = None, via: str = "",
                      now: float | None = None) -> Turn:
    """A finished task's summary (pipeline.run_task) as a turn. memo: what the pipeline kept in
    memory only (facts, rule action), never written to the run log."""
    memo = memo or {}
    followup = " ".join(str(summary.get("followup") or "").split())
    return Turn(said=_trim(said, 300), resolved=_trim(summary.get("resolved_task") or "", 300),
                route=str(summary.get("route") or ""), outcome=str(summary.get("outcome") or ""),
                final_text=_trim(summary.get("final_text"), FINAL_CHARS),
                answer=_trim(summary.get("answer"), ANSWER_CHARS),
                followup=_trim(followup, FINAL_CHARS),
                offer_task=_trim(summary.get("followup_task") or "", 300) if followup.endswith("?") else "",
                facts=[_trim(f, FACT_CHARS) for f in (memo.get("facts") or [])][:MAX_FACTS],
                rule_action=memo.get("rule_action"), via=via, reveal=memo.get("reveal"),
                choice=memo.get("choice"), mode=str(summary.get("mode") or ""),
                ts=time.time() if now is None else now)


class Conversation:
    """The recent turns, newest last. Thread-safe: tasks end on the runner's thread while the
    app and the phone read the thread."""

    def __init__(self, max_turns: int = MAX_TURNS, idle_secs: float = IDLE_SECS, clock=time.time,
                 on_change=None):
        self._turns: deque[Turn] = deque(maxlen=max_turns)
        self.idle_secs = idle_secs
        self.clock = clock
        self.on_change = on_change   # (turns as public dicts, reason) -> None: the event bus
        self._lock = threading.Lock()

    def _expire(self) -> bool:
        """Drops everything after IDLE_SECS without a task. True when something went."""
        if self._turns and self.clock() - self._turns[-1].ts > self.idle_secs:
            self._turns.clear()
            return True
        return False

    def turns(self) -> list[Turn]:
        with self._lock:
            gone = self._expire()
            out = list(self._turns)
        if gone:
            self._changed("expired")
        return out

    def add(self, turn: Turn) -> None:
        with self._lock:
            self._expire()
            turn.ts = self.clock()
            self._turns.append(turn)
        self._changed("turn")

    def clear(self, reason: str = "cleared") -> bool:
        with self._lock:
            had = bool(self._turns)
            self._turns.clear()
        self._changed(reason)
        return had

    def drop_offer(self) -> None:
        """The last offer was answered (yes or no): a later "yes" doesn't accept it again."""
        with self._lock:
            if self._turns:
                self._turns[-1].offer_task = ""

    def last(self) -> Turn | None:
        t = self.turns()
        return t[-1] if t else None

    def public(self) -> list[dict]:
        return [t.public() for t in self.turns()]

    def _changed(self, reason: str) -> None:
        if self.on_change:
            try:
                self.on_change(self.public_unlocked(), reason)
            except Exception:
                pass

    def public_unlocked(self) -> list[dict]:
        with self._lock:
            return [t.public() for t in self._turns]

    def block(self, max_chars: int = BLOCK_CHARS) -> str:
        """The "Conversation so far" note for the planner, newest last. Empty when there's
        nothing. Older turns are dropped first to stay under max_chars."""
        lines = [_turn_lines(i, t) for i, t in enumerate(self.turns(), 1)]
        if not lines:
            return ""
        head = ("Conversation so far (the person's recent tasks with you, oldest first, newest last). Use it to "
                "resolve what the task refers to:")
        while lines and len(head) + sum(len(x) + 1 for x in lines) > max_chars:
            lines.pop(0)
        return head + "\n" + "\n".join(lines) if lines else ""


def _turn_lines(i: int, t: Turn) -> str:
    out = [f"{i}. They said: {t.said}"]
    if t.resolved and t.resolved != t.said:
        out.append(f"   Meaning: {t.resolved}")
    result = t.final_text or "-"
    out.append(f"   Result ({t.outcome or '?'}, {t.route or '?'}): {result}")
    if t.answer:
        out.append("   Answer: " + t.answer.replace("\n", "\n           "))
    if t.followup:
        out.append(f"   You then said: {t.followup}" + (f" (yes = {t.offer_task})" if t.offer_task else ""))
    if t.facts:
        out.append("   Seen: " + "; ".join(t.facts))
    return "\n".join(out)


def tokens(text: str) -> int:
    return (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN if text else 0


# ---- what needs the conversation -------------------------------------------------------------- #

def _rx(*alts: str) -> re.Pattern:
    return re.compile(r"^(?:" + "|".join(alts) + r")$", re.I)


_A_LITTLE = r"(?:(?:a\s+)?(?:little|bit|tad|touch|lil)\s+(?:bit\s+)?|(?:a\s+)?(?:bit|lot)\s+|thoda\s+(?:sa\s+)?|some\s+)?"
_MORE = _rx(_A_LITTLE + r"(?:more|higher|louder|brighter|up)(?:\s+please)?", r"turn\s+it\s+up", r"(?:some|thoda|aur)\s+more",
            r"aur", r"aur\s+(?:thoda|zyada)", r"(?:make\s+it\s+|go\s+)?" + _A_LITTLE + r"(?:louder|brighter|higher)",
            r"more\s+(?:please|than\s+that)", r"increase\s+(?:it|that)(?:\s+(?:a\s+)?(?:little|bit))?")
_LESS = _rx(_A_LITTLE + r"(?:less|lower|quieter|softer|dimmer|down)(?:\s+please)?", r"turn\s+it\s+down",
            r"(?:make\s+it\s+|go\s+)?" + _A_LITTLE + r"(?:quieter|softer|dimmer|lower)", r"thoda\s+kam", r"kam",
            r"decrease\s+(?:it|that)(?:\s+(?:a\s+)?(?:little|bit))?", r"reduce\s+(?:it|that)(?:\s+(?:a\s+)?(?:little|bit))?")
_AGAIN = _rx(r"again", r"once\s+more", r"one\s+more\s+time", r"(?:do\s+)?(?:it|that|the\s+same)\s+again",
             r"do\s+(?:it|that)\s+again", r"repeat(?:\s+(?:it|that))?", r"same\s+again", r"phir\s+se", r"dobara",
             r"ek\s+baar\s+(?:aur|phir)", r"(?:one\s+)?more\s+time")
_UNDO = _rx(r"undo(?:\s+(?:it|that|this))?", r"revert(?:\s+(?:it|that))?", r"put\s+it\s+back", r"change\s+it\s+back",
            r"take\s+(?:it|that)\s+back", r"(?:go\s+)?back\s+to\s+(?:how|what)\s+it\s+was", r"wapas\s+kar\s+do")
_YES = _rx(r"yes", r"yeah", r"yep", r"yup", r"sure", r"ok(?:ay)?", r"ok(?:ay)?\s+do\s+(?:it|that)", r"go\s+ahead",
           r"please\s+do", r"do\s+(?:it|that)", r"yes\s+please", r"yes\s+do\s+(?:it|that)", r"sure\s+do\s+(?:it|that)",
           r"(?:yes|yeah|sure),?\s+go\s+ahead", r"haan", r"ha", r"haan\s+(?:ji|karo|kar\s+do)", r"kar\s+do", r"do\s+so",
           r"sounds\s+good", r"let'?s\s+do\s+(?:it|that)", r"(?:yes|sure)\s+(?:open|do|send|reply)\s+(?:it|that)")
_NEW = _rx(r"(?:start\s+)?(?:a\s+)?new\s+(?:conversation|chat|topic)", r"start\s+over", r"start\s+fresh",
           r"forget\s+(?:that|it|this|all\s+that|everything|what\s+i\s+said)", r"clear\s+(?:the\s+)?(?:conversation|chat|context)",
           r"reset(?:\s+(?:the\s+)?(?:conversation|chat|context))?", r"never\s*mind,?\s+(?:forget\s+(?:it|that)|start\s+over)")

# Words that only make sense with something said before. A pronoun right after an action verb
# ("reply to it", "send that", "open them"), possessives (his/her/their), "the second one" etc.
_LEANS = re.compile(
    r"\b(?:that one|this one|the other one|the same one|the (?:first|second|third|fourth|fifth|last|previous|"
    r"latest|top|other|next|1st|2nd|3rd|4th|5th) (?:one|email|mail|message|result|link|file|item|video|game|tab|"
    r"note|event|song|chat|thread|page|article|story|ones)"
    r"|(?:that|those|these) (?:emails?|mails?|files?|messages?|documents?|docs?|links?|chats?|attachments?|folders?|"
    r"notes?|events?|meetings?|threads?|pdfs?|results?|pages?|videos?|songs?|games?|ones)"
    r"|his|her|their|hers|theirs|him|them"
    r"|as before|like before|same as before|same thing|doosra wala|dusra wala|pehla wala|wahi wala|usko|uska|uski|"
    r"isko|iska|iski|unko|unka|unki)\b", re.I)
_VERB_IT = re.compile(
    r"\b(?:do|redo|undo|reply\s+to|respond\s+to|answer|send|forward|open|close|delete|remove|trash|archive|share|"
    r"save|move|copy|play|read|summari[sz]e|translate|print|email|mail|attach|pin|star|bookmark|download|"
    r"upload|edit|rename|fix|search\s+for|look\s+up|google|show\s+me|explain|call|text|message|book|"
    r"accept|decline|cancel|schedule|add|install|finish|continue|resume|try)\s+(?:it|that|this|them|those|these)\b"
    r"(?!'s|\s+(?:week|weekend|month|year|morning|afternoon|evening|night|time|quarter|semester)\b)",
    re.I)
_SHORT_PRONOUN = re.compile(r"\b(?:it|that|this|them|those|these|there|woh|wo|vo|ye|yeh)\b", re.I)


def _clean(task: str) -> str:
    from saarthi.rules import clean_command
    return clean_command(task).rstrip(".!?").strip()


def adjustment(task: str) -> str | None:
    """'again', 'more', 'less' or 'undo' for a whole short command, or None."""
    t = _clean(task)
    for kind, rx in (("again", _AGAIN), ("more", _MORE), ("less", _LESS), ("undo", _UNDO)):
        if rx.match(t):
            return kind
    return None


def is_yes(task: str) -> bool:
    return bool(_YES.match(_clean(task)))


def is_new_conversation(task: str) -> bool:
    """"new conversation", "forget that", "start over": clear the short-term memory. ("forget
    that Rahul ..." is about a remembered fact: memory.py.)"""
    return bool(_NEW.match(_clean(task)))


def referential(task: str) -> bool:
    """The task leans on what was said before. A regex, no model call. Cheap and a little
    generous: a false positive only means the rules are skipped and the planner gets the
    conversation; a pronoun in a sentence that names its own thing ("open Notes and make it
    bigger", "what time is it in Tokyo") doesn't count."""
    t = _clean(task)
    if not t:
        return False
    if adjustment(t) or is_yes(t):
        return True
    if _LEANS.search(t) or _VERB_IT.search(t):
        return True
    words = t.split()
    return len(words) <= 4 and bool(_SHORT_PRONOUN.search(t)) and not re.search(
        r"\b(?:what|who|where|when|how|is it|was it)\b", t, re.I)
