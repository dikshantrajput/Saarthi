"""Two follow-ups decided without a model call (pipeline.plan_task):

- "show it to me" after a task that made or changed something: open it again where it was made
  (the last turn's reveal target), never in another service.
- "calendar" when it could mean Apple Calendar or Google Calendar and nothing says which: ask once,
  "Apple Calendar or Google Calendar?", and keep the answer as a remembered fact (memory.py), so it is
  never asked again.
"""

from __future__ import annotations

import re

# ---- show it to me ----------------------------------------------------------------------------- #

_SHOW_PRONOUN = re.compile(
    r"\b(?:show|open|display|pull\s+up|bring\s+up|let\s+me\s+see)\s+(?:me\s+)?(?:it|that|this|them)\b"
    r"|\bshow\s+(?:it|that|this|them)\s+to\s+me\b"
    r"|^\s*(?:and\s+)?(?:show\s+me|let\s+me\s+see)(?:\s+(?:as\s+well|too|also|please|now))*\s*[.!?]*\s*$"
    r"|\bwhere\s+is\s+it\b", re.I)
_SHOW_NOUN = re.compile(r"\b(?:show|open|display|pull\s+up|bring\s+up)\s+(?:me\s+)?(?:the|my)\s+"
                        r"(?P<noun>calendar|event|meeting|appointment|draft|email|file|document|note|reminder|folder)\b",
                        re.I)
NOUN_KINDS = {"calendar": ("event", "day"), "event": ("event", "day"), "meeting": ("event", "day"),
              "appointment": ("event", "day"), "draft": ("mail_draft", "url"), "email": ("mail_draft", "url"),
              "file": ("file",), "document": ("file",), "folder": ("file",), "note": ("note",),
              "reminder": ("reminder",)}
# Something else to do besides looking: that's a task for the planner, not a reveal.
_OTHER_WORK = re.compile(r"\b(?:delete|remove|cancel|send|move|change|switch|rename|reply|forward|add|make|create|"
                         r"edit|update|invite|share|print|copy|attach|reschedule|book)\b", re.I)
_SERVICES = re.compile(r"\b(?:google|gmail|gcal|outlook|icloud|apple|mail\s+app|safari|chrome|finder)\b", re.I)


def wants_to_see(task: str, target: dict | None) -> bool:
    """"show it to me", "open it", "can you open the calendar and show it to me": the last result,
    again, in the same place. False when the task does more than look, or names another service."""
    if not target:
        return False
    t = " ".join((task or "").split())
    if not t or len(t.split()) > 25 or _OTHER_WORK.search(t):
        return False
    named = {m.lower() for m in _SERVICES.findall(t)}
    app = (target.get("app") or "").lower()
    if named and not any(n in app or (n == "apple" and app == "calendar") for n in named):
        return False  # "show it in Google Calendar": the person named another service
    if _SHOW_PRONOUN.search(t):
        return True
    m = _SHOW_NOUN.search(t)
    return bool(m and target.get("kind") in NOUN_KINDS.get(m["noun"].lower(), ()))


# ---- which calendar ------------------------------------------------------------------------------ #

CALENDAR_QUESTION = "Apple Calendar or Google Calendar?"
_CALENDAR = re.compile(r"\bcalendar\b", re.I)
_NAMED_CALENDAR = re.compile(r"\b(?:google|gcal|g\s*cal|apple|icloud|outlook|ical|calendar\s+app|mac\s+calendar)\b",
                             re.I)
_PREFERENCE = re.compile(r"\b(?:apple|google)\s+calendar\b", re.I)
_APPLE = re.compile(r"^(?:the\s+)?(?:apple(?:\s+calendar)?|apple\s+one|icloud|ical|calendar\s+app|the\s+calendar\s+app|"
                    r"mac(?:\s+one|\s+calendar)?|the\s+mac\s+one|the\s+first\s+one|first|apple\s+wala|local)"
                    r"(?:\s+please)?[.!]?$", re.I)
_GOOGLE = re.compile(r"^(?:the\s+)?(?:google(?:\s+calendar)?|google\s+one|gcal|g\s*cal|the\s+second\s+one|second|"
                     r"browser|web|google\s+wala)(?:\s+please)?[.!]?$", re.I)
FACTS = {"apple": "I use Apple Calendar (the Calendar app on this Mac), not Google Calendar.",
         "google": "I use Google Calendar (in the browser), not Apple Calendar."}
NAMES = {"apple": "Apple Calendar", "google": "Google Calendar"}


def calendar_preference(memory) -> str | None:
    """'apple' | 'google' from a remembered fact, or None."""
    if memory is None:
        return None
    for f in memory.facts():
        m = _PREFERENCE.search(f.get("text", ""))
        if m and not re.search(r"\bnot\s+" + re.escape(m.group(0)), f["text"], re.I):
            return "apple" if m.group(0).lower().startswith("apple") else "google"
    return None


def needs_calendar_choice(task: str, memory, conversation) -> bool:
    """The task says "calendar", names neither, and nothing remembered or recent says which."""
    if conversation is None or not _CALENDAR.search(task or "") or _NAMED_CALENDAR.search(task or ""):
        return False
    if calendar_preference(memory):
        return False
    for turn in conversation.turns()[-3:]:   # the last few tasks already used one: keep using it
        seen = " ".join(turn.facts) + " " + (turn.reveal or {}).get("app", "")
        if re.search(r"apple calendar|calendar\.google|google calendar|\bCalendar\b", seen):
            return False
    return True


def calendar_answer(task: str) -> str | None:
    """'apple' | 'google' when the task answers the question, else None."""
    from saarthi.rules import clean_command
    t = clean_command(task).strip()
    if _APPLE.match(t):
        return "apple"
    if _GOOGLE.match(t):
        return "google"
    return None


def with_calendar(task: str, which: str) -> str:
    """The original task with the calendar named: "add a meeting at 12 to my calendar (Apple Calendar)"."""
    return f"{task.rstrip(' .?!')} (in {NAMES[which]})"
