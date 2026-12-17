"""The planner's `calendar` tool: Apple Calendar events through EventKit.

Why not AppleScript to Calendar.app: it needs its own Automation prompt, it is slow (seconds per
call), and its date syntax is easy to get wrong (one run failed on `start of d`). EventKit needs one
Calendar privacy grant (Setup asks for it), takes plain local times, and gives every event an id
the next step can use ("switch that meeting to three").

Actions: create, find, move, delete, show. Times are local, "YYYY-MM-DDTHH:MM". `show` opens the
Calendar app on the event (reveal), the same app where it was made, never a web calendar.

Tests use FakeCalendar (tests/fake_calendar.py) through the same interface as EventKitCalendar.
"""

from __future__ import annotations

import threading
from datetime import date, datetime, timedelta

from saarthi import automation

DEFAULT_MINUTES = 60
CALENDAR_ACCESS_HELP = ("Saarthi isn't allowed to use your calendars. Allow it in System Settings > Privacy & "
                        "Security > Calendars (Full Access), then try again.")


def parse_time(text, now: datetime | None = None) -> datetime:
    """'2026-12-17T12:00' (or with a space, or seconds) as a local datetime."""
    s = str(text or "").strip().replace(" ", "T")
    if not s:
        raise ValueError("a start time is needed, as YYYY-MM-DDTHH:MM (local time)")
    try:
        return datetime.fromisoformat(s).replace(tzinfo=None)
    except ValueError:
        raise ValueError(f"can't read the time {text!r}: use YYYY-MM-DDTHH:MM, local time") from None


def parse_day(text, now: datetime | None = None) -> date:
    now = now or datetime.now()
    s = str(text or "").strip().lower()
    if s in ("", "today"):
        return now.date()
    if s == "tomorrow":
        return now.date() + timedelta(days=1)
    if s == "yesterday":
        return now.date() - timedelta(days=1)
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise ValueError(f"can't read the day {text!r}: use YYYY-MM-DD") from None


def when(e: dict) -> str:
    s, t = datetime.fromisoformat(e["start"]), datetime.fromisoformat(e["end"])
    return f"{s:%a %d %b} {s:%H:%M}–{t:%H:%M}"


def result_line(action: str, e: dict, now: datetime | None = None) -> str:
    """What the person hears after a calendar change: "Added — 12:00 today." """
    now = now or datetime.now()
    s = datetime.fromisoformat(e["start"])
    days = (s.date() - now.date()).days
    day = "today" if days == 0 else "tomorrow" if days == 1 else f"on {s:%a %d %b}"
    verb = {"create": "Added", "move": "Moved"}.get(action, "Done")
    return f"{verb} — {s:%H:%M} {day}."


def line(e: dict) -> str:
    return f"'{e['title']}' {when(e)} in '{e['calendar']}' (id {e['id']})"


class EventKitCalendar:
    """Apple Calendar through EventKit (PyObjC). One store per engine process."""

    def __init__(self):
        import EventKit
        self.EK = EventKit
        self.store = EventKit.EKEventStore.alloc().init()

    # ---- access -------------------------------------------------------------------------------- #

    def access(self) -> str:
        """'full' | 'write_only' | 'denied' | 'not_determined' | 'restricted'."""
        code = int(self.EK.EKEventStore.authorizationStatusForEntityType_(self.EK.EKEntityTypeEvent))
        return {0: "not_determined", 1: "restricted", 2: "denied", 3: "full", 4: "write_only"}.get(code, "denied")

    def ensure_access(self, timeout: float = 120) -> None:
        state = self.access()
        if state == "full":
            return
        if state == "not_determined":  # Setup normally asked already; the terminal asks here, once
            done, result = threading.Event(), {}

            def handler(granted, error):
                result["ok"] = bool(granted)
                done.set()
            if hasattr(self.store, "requestFullAccessToEventsWithCompletion_"):
                self.store.requestFullAccessToEventsWithCompletion_(handler)
            else:
                self.store.requestAccessToEntityType_completion_(self.EK.EKEntityTypeEvent, handler)
            done.wait(timeout)
            if result.get("ok"):
                self.store = self.EK.EKEventStore.alloc().init()  # a fresh store sees the new grant
                return
        raise PermissionError(CALENDAR_ACCESS_HELP)

    # ---- conversions ----------------------------------------------------------------------------- #

    def _nsdate(self, dt: datetime):
        from Foundation import NSDate
        return NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())

    @staticmethod
    def _dt(nsdate) -> datetime:
        return datetime.fromtimestamp(nsdate.timeIntervalSince1970())

    def _event(self, ev) -> dict:
        cal = ev.calendar()
        return dict(id=str(ev.eventIdentifier()), uid=str(ev.calendarItemExternalIdentifier() or ""),
                    title=str(ev.title() or ""), start=self._dt(ev.startDate()).isoformat(timespec="minutes"),
                    end=self._dt(ev.endDate()).isoformat(timespec="minutes"),
                    calendar=str(cal.title()) if cal is not None else "", all_day=bool(ev.isAllDay()))

    def _calendar(self, name: str | None):
        if not name:
            cal = self.store.defaultCalendarForNewEvents()
            if cal is None:
                raise ValueError("there's no default calendar to add to: name one")
            return cal
        cals = self.store.calendarsForEntityType_(self.EK.EKEntityTypeEvent)
        for c in cals:
            if str(c.title()).lower() == name.lower() and c.allowsContentModifications():
                return c
        names = ", ".join(str(c.title()) for c in cals if c.allowsContentModifications())
        raise ValueError(f"no calendar named {name!r} you can add to. Calendars: {names}")

    def _get(self, event_id: str):
        ev = self.store.eventWithIdentifier_(event_id)
        if ev is None:
            raise ValueError(f"no event with id {event_id!r}: find it first")
        return ev

    # ---- the actions -------------------------------------------------------------------------- #

    def calendars(self) -> list[str]:
        return [str(c.title()) for c in self.store.calendarsForEntityType_(self.EK.EKEntityTypeEvent)
                if c.allowsContentModifications()]

    def create(self, title: str, start: datetime, minutes: int, calendar: str | None) -> dict:
        ev = self.EK.EKEvent.eventWithEventStore_(self.store)
        ev.setTitle_(title)
        ev.setStartDate_(self._nsdate(start))
        ev.setEndDate_(self._nsdate(start + timedelta(minutes=minutes)))
        ev.setCalendar_(self._calendar(calendar))
        ok, err = self.store.saveEvent_span_commit_error_(ev, self.EK.EKSpanThisEvent, True, None)
        if not ok:
            raise RuntimeError(f"Calendar didn't save the event: {err}")
        return self._event(ev)

    def find(self, start: datetime, end: datetime, query: str | None) -> list[dict]:
        pred = self.store.predicateForEventsWithStartDate_endDate_calendars_(self._nsdate(start), self._nsdate(end), None)
        events = [self._event(e) for e in (self.store.eventsMatchingPredicate_(pred) or [])]
        q = (query or "").lower().split()
        return sorted([e for e in events if all(w in e["title"].lower() for w in q)], key=lambda e: e["start"])

    def move(self, event_id: str, start: datetime, minutes: int | None) -> dict:
        ev = self._get(event_id)
        length = timedelta(minutes=minutes) if minutes else self._dt(ev.endDate()) - self._dt(ev.startDate())
        ev.setStartDate_(self._nsdate(start))
        ev.setEndDate_(self._nsdate(start + length))
        ok, err = self.store.saveEvent_span_commit_error_(ev, self.EK.EKSpanThisEvent, True, None)
        if not ok:
            raise RuntimeError(f"Calendar didn't save the change: {err}")
        return self._event(ev)

    def delete(self, event_id: str) -> dict:
        ev = self._get(event_id)
        info = self._event(ev)
        ok, err = self.store.removeEvent_span_commit_error_(ev, self.EK.EKSpanThisEvent, True, None)
        if not ok:
            raise RuntimeError(f"Calendar didn't delete the event: {err}")
        return info

    def get(self, event_id: str) -> dict:
        return self._event(self._get(event_id))

    def show(self, event: dict | None, day: date | None, runner=None) -> tuple[bool, str]:
        """Open the Calendar app on the event (or the day). AppleScript `show` when Saarthi may
        already script Calendar; otherwise Calendar's own ical:// link, which needs no permission.
        Never shows an Automation prompt in the middle of a task."""
        from saarthi.macos import osascript, sh
        run_script = runner or osascript
        if automation.state("Calendar") == "allowed":
            script = show_script(event, day)
            ok, out = run_script(script)
            if ok:
                return True, "showing it in Calendar"
        if event is not None and event.get("uid"):
            ok, out = sh(["open", f"ical://ekevent/{event['uid']}?method=show&options=more"])
            if ok:
                return True, "showing it in Calendar"
        ok, out = sh(["open", "-a", "Calendar"])
        return ok, ("opened Calendar" if ok else out)


def _date_lines(var: str, dt: datetime) -> str:
    """AppleScript that builds a date without parsing a string (locale-proof): day 1 first, so
    setting the month can never overflow (31 Jan -> February)."""
    return (f"set {var} to current date\nset day of {var} to 1\nset year of {var} to {dt.year}\n"
            f"set month of {var} to {dt.month}\nset day of {var} to {dt.day}\n"
            f"set time of {var} to {dt.hour * 3600 + dt.minute * 60}")


def show_script(event: dict | None, day: date | None) -> str:
    """Tested shape (Calendar's dictionary: show, switch view, view calendar at)."""
    target = datetime.fromisoformat(event["start"]) if event else datetime.combine(day or date.today(), datetime.min.time())
    lines = [_date_lines("d", target), 'tell application "Calendar"', "activate", "switch view to day view",
             "view calendar at d"]
    if event and event.get("uid"):
        cal = event["calendar"].replace('"', '\\"')
        uid = event["uid"].replace('"', '\\"')
        lines.append(f'try\nshow (first event of calendar "{cal}" whose uid is "{uid}")\nend try')
    lines.append("end tell")
    return "\n".join(lines)


_backend = None


def backend():
    """The process's EventKit calendar (made on first use)."""
    global _backend
    if _backend is None:
        _backend = EventKitCalendar()
    return _backend


def run(a: dict, cal=None, now: datetime | None = None) -> tuple[bool, str, dict | None]:
    """The calendar tool. (ok, output for the model, the event it changed or showed, or None)."""
    cal = cal or backend()
    now = now or datetime.now()
    action = str(a.get("action") or "").lower()
    try:
        cal.ensure_access()
    except PermissionError as e:
        return False, str(e), None
    minutes = int(a["minutes"]) if a.get("minutes") else None
    if action == "create":
        title = " ".join(str(a.get("title") or "").split()) or "Meeting"
        e = cal.create(title, parse_time(a.get("start"), now), minutes or DEFAULT_MINUTES, a.get("calendar"))
        return True, "Created " + line(e), e
    if action == "find":
        if a.get("start"):
            start = parse_time(a["start"], now)
            end = parse_time(a["end"], now) if a.get("end") else start + timedelta(days=1)
        else:
            d = parse_day(a.get("day"), now)
            start = datetime.combine(d, datetime.min.time())
            end = start + timedelta(days=1)
        found = cal.find(start, end, a.get("query"))
        if not found:
            return True, f"No events{' matching ' + repr(a['query']) if a.get('query') else ''} from {start:%a %d %b %H:%M} to {end:%a %d %b %H:%M}.", None
        return True, f"{len(found)} event(s):\n" + "\n".join(line(e) for e in found[:30]), None
    if action == "move":
        if not a.get("id"):
            return False, "move needs the event's id: find it first", None
        e = cal.move(str(a["id"]), parse_time(a.get("start"), now), minutes)
        return True, "Moved to " + line(e), e
    if action == "delete":
        if not a.get("id"):
            return False, "delete needs the event's id: find it first", None
        e = cal.delete(str(a["id"]))
        return True, "Deleted " + line(e), None
    if action == "show":
        e = cal.get(str(a["id"])) if a.get("id") else None
        d = None if e else parse_day(a.get("day"), now)
        ok, out = cal.show(e, d)
        return ok, out, e
    return False, f"unknown calendar action {action!r}: use create, find, move, delete or show", None
