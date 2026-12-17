"""A calendar with the same interface as calendar_kit.EventKitCalendar, in memory. Records what was
shown, so tests can check the result was revealed in Calendar (and nowhere else)."""
from datetime import datetime, timedelta

from saarthi.calendar_kit import CALENDAR_ACCESS_HELP


class FakeCalendar:
    def __init__(self, access: str = "full"):
        self.events: dict[str, dict] = {}
        self.shown: list = []
        self._access = access
        self._n = 0

    def ensure_access(self):
        if self._access != "full":
            raise PermissionError(CALENDAR_ACCESS_HELP)

    def _event(self, eid, title, start: datetime, end: datetime, calendar="Calendar"):
        return dict(id=eid, uid=f"UID-{eid}", title=title, start=start.isoformat(timespec="minutes"),
                    end=end.isoformat(timespec="minutes"), calendar=calendar, all_day=False)

    def create(self, title, start, minutes, calendar):
        self._n += 1
        eid = f"EV{self._n}"
        self.events[eid] = self._event(eid, title, start, start + timedelta(minutes=minutes), calendar or "Calendar")
        return dict(self.events[eid])

    def find(self, start, end, query):
        q = (query or "").lower().split()
        out = [e for e in self.events.values()
               if start <= datetime.fromisoformat(e["start"]) < end and all(w in e["title"].lower() for w in q)]
        return sorted(out, key=lambda e: e["start"])

    def get(self, eid):
        if eid not in self.events:
            raise ValueError(f"no event with id {eid!r}: find it first")
        return dict(self.events[eid])

    def move(self, eid, start, minutes):
        e = self.get(eid)
        length = timedelta(minutes=minutes) if minutes else \
            datetime.fromisoformat(e["end"]) - datetime.fromisoformat(e["start"])
        self.events[eid] = self._event(eid, e["title"], start, start + length, e["calendar"])
        return dict(self.events[eid])

    def delete(self, eid):
        return self.events.pop(eid)

    def show(self, event, day):
        self.shown.append(("event", event["id"]) if event else ("day", str(day)))
        return True, "showing it in Calendar"
