"""Show the result where the work happened.

After a background change (an event added, a draft made, a file saved), the person should see it
in the same app: the event in Calendar, the file in Finder, the draft in Mail or in the same
browser tab's service. "Show it to me" later uses the same target, never another service: an
event made in Apple Calendar is never looked for in Google Calendar.

A target is a small dict, kept in the conversation (memory only, never the run log):
  {"kind": "event", "app": "Calendar", "event": {...calendar_kit event...}}
  {"kind": "day", "app": "Calendar", "day": "2026-12-17"}
  {"kind": "file", "app": "Finder", "path": "~/Desktop/report.pdf"}
  {"kind": "url", "app": "Google Chrome", "url": "https://mail.google.com/..."}
  {"kind": "note" | "reminder" | "mail_draft", "app": "Notes" | "Reminders" | "Mail", "name": "Groceries"}
  {"kind": "app", "app": "Notes"}

No Automation prompt ever appears here: AppleScript is used only for an app Saarthi may already
script (automation.state), otherwise the route is `open`, which needs no permission.
"""

from __future__ import annotations

import os
from datetime import date

from saarthi import automation
from saarthi.macos import as_str, open_app, open_url, osascript, sh

KINDS = ("event", "day", "file", "url", "note", "reminder", "mail_draft", "app")
APP_OF = {"event": "Calendar", "day": "Calendar", "file": "Finder", "note": "Notes", "reminder": "Reminders",
          "mail_draft": "Mail"}


def target_from_tool(a: dict) -> dict | None:
    """The reveal tool's arguments as a target, or None when they don't make one."""
    kind = str(a.get("what") or "").lower()
    value = str(a.get("target") or "").strip()
    app = str(a.get("app") or "").strip() or APP_OF.get(kind, "")
    if kind not in KINDS or (kind != "app" and not value) or (kind == "app" and not (app or value)):
        return None
    t: dict = {"kind": kind, "app": app or value}
    if kind == "event":
        t["event_id"] = value
    elif kind == "day":
        t["day"] = value
    elif kind == "file":
        t["path"] = value
    elif kind == "url":
        t["url"] = value
    elif kind in ("note", "reminder", "mail_draft"):
        t["name"] = value
    return t


def describe(t: dict) -> str:
    """For the conversation's facts: 'made in Calendar: event 'Meeting' Thu 17 Dec 12:00'."""
    k = t.get("kind")
    if k == "event" and t.get("event"):
        e = t["event"]
        return f"Apple Calendar (the Calendar app) event '{e.get('title')}' at {e.get('start')} (id {e.get('id')})"
    if k == "url":
        return f"{t.get('url', '')[:100]} in {t.get('app') or 'the browser'}"
    if k == "file":
        return f"file {t.get('path')} (Finder)"
    if k in ("note", "reminder", "mail_draft"):
        return f"{k.replace('_', ' ')} '{t.get('name')}' in {t.get('app')}"
    if k == "day":
        return f"Calendar day {t.get('day')}"
    return f"the {t.get('app')} app"


def show(t: dict, calendar=None, script_runner=None, can_script=None) -> tuple[bool, str]:
    """Reveal the target. (ok, what happened). calendar: a calendar_kit backend (tests: a fake).
    can_script(app) -> bool: may Saarthi already script the app (no prompt)."""
    run = script_runner or osascript
    allowed = can_script or (lambda app: automation.state(app) == "allowed")
    kind = t.get("kind")
    if kind in ("event", "day"):
        from saarthi import calendar_kit
        cal = calendar or calendar_kit.backend()
        event = t.get("event")
        if event is None and t.get("event_id"):
            event = cal.get(t["event_id"])
        day = None if event else (date.fromisoformat(t["day"][:10]) if t.get("day") else date.today())
        return cal.show(event, day)
    if kind == "file":
        path = os.path.expanduser(t.get("path", ""))
        ok, out = sh(["open", "-R", path])
        return ok, (f"showing {os.path.basename(path)} in Finder" if ok else out or f"can't find {path}")
    if kind == "url":
        return open_url(t["url"], t.get("app") or None)
    if kind == "note":
        if allowed("Notes"):
            ok, out = run(f'tell application "Notes"\nactivate\nshow note {as_str(t["name"])}\nend tell')
            if ok:
                return True, f"showing the note {t['name']!r}"
        return open_app("Notes")
    if kind == "reminder":
        if allowed("Reminders"):
            ok, out = run(f'tell application "Reminders"\nactivate\nshow (first reminder whose name is '
                          f'{as_str(t["name"])})\nend tell')
            if ok:
                return True, f"showing the reminder {t['name']!r}"
        return open_app("Reminders")
    if kind == "mail_draft":
        if allowed("Mail"):
            ok, out = run(f'tell application "Mail"\nactivate\nset m to first message of drafts mailbox whose '
                          f'subject is {as_str(t["name"])}\nopen m\nend tell')
            if ok:
                return True, f"showing the draft {t['name']!r}"
        return open_app("Mail")
    if kind == "app":
        return open_app(t.get("app") or "")
    return False, f"can't show a {kind!r}"
