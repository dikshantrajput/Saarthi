"""The planner's tools: JSON schemas, the prompt that ranks them, and how each one runs."""

from __future__ import annotations

import time

from saarthi import overlay_client as fx
from saarthi.intents import describe
from saarthi.keyboard import press_combo, type_text
from saarthi.macos import (
    HOME,
    HOME_SCAN_MESSAGE,
    app_dictionary,
    find_files,
    home_scan,
    list_shortcuts,
    media_key,
    open_app,
    open_url,
    osascript,
    sh,
)
from saarthi.safety import always_asks, risk_reason


def fn(name: str, description: str, props: dict) -> dict:
    return {"type": "function", "name": name, "description": description, "strict": True,
            "parameters": {"type": "object", "properties": props, "required": list(props),
                           "additionalProperties": False}}


NSTR = {"type": ["string", "null"]}
# A short sentence for the approval card and for speaking it aloud (intents.py). Only on the calls a
# template can't describe; the rest get templates. Few words: it is written on every such call.
# What done's summary is: the line said to the person at the end. A person at the Mac sees the
# result; they want to hear about what they asked for, not the route taken to it.
SUMMARY_RULE = ("Spoken to the user. Talk about what they wanted, not what you did. Never name apps, browsers, "
                "sites, menus or clicks unless the user named them. At most 8 words. Warm, natural, varied.")
# The one useful thing after a task (narrator.py speaks it after the result, with a pause).
FOLLOWUP_RULE = ("Optional, usually null. One sentence, at most 15 words, said after the result, only when it "
                 "clearly helps: an offer of the natural next step (\"Want me to open his latest game?\"), or a "
                 "fact that matters for what they asked (\"He's been world number one since 2011.\"). Facts only "
                 "if they're on the page you read, or stable, well known and certain; otherwise offer a next step "
                 "or leave it null. null for routine tasks (volume, dark mode, opening apps, media), and never "
                 "about their private data beyond what they asked to see.")
READ_TEXT_CHARS = 4000  # default cap of read_text: every later model call re-sends it
READ_TEXT_MAX = 8000    # the most the model can ask for
INTENT = {"type": "string", "description": "what this does for the user, under 12 plain words, no code, "
          "e.g. 'Send the email to Rahul with report.pdf attached'"}
TOOLS = [
    # one-shot, no UI
    fn("run_shell", "Run a zsh command (cwd = home) and get its output. Prefer this for anything a CLI can do: "
       "files (ls, mkdir, cp; to locate by name use find_files, never find/du/grep -r over ~), system (pmset, networksetup, defaults read), media (ffmpeg), "
       "clipboard (pbcopy/pbpaste), apps (open -a). Exit code 0 with no output means success.",
       {"command": {"type": "string"}, "intent": INTENT}),
    fn("run_applescript", "Run AppleScript via osascript and return its output. Only when there's no accessibility, "
       "menu or shell route: each scripted app asks the person once for permission. For Apple Calendar events use "
       "the calendar tool instead. Check app_dictionary first if unsure of the exact commands.",
       {"script": {"type": "string"}, "intent": INTENT}),
    fn("calendar", "Apple Calendar (the Calendar app) through EventKit: no AppleScript, no date syntax to get wrong. "
       "Times are local, 'YYYY-MM-DDTHH:MM'. create: title, start, minutes (null = 60), calendar (null = the "
       "default). find: query (title words, or null for all) and day ('YYYY-MM-DD', null = today), or start and "
       "end. move: id (from find or create) and the new start (keeps its length unless minutes). delete: id. "
       "show: id (or day) opens it in the Calendar app. Not for Google Calendar: that one is in the browser.",
       {"action": {"type": "string", "enum": ["create", "find", "move", "delete", "show"]},
        "title": NSTR, "start": NSTR, "end": NSTR, "minutes": {"type": ["integer", "null"]}, "day": NSTR,
        "query": NSTR, "id": NSTR, "calendar": NSTR, "intent": INTENT}),
    fn("reveal", "Show the result to the person in the app where you did the work: what 'event' (target = the "
       "calendar tool's id, app Calendar), 'day' (YYYY-MM-DD), 'file' (target = path, shown in Finder), 'url' "
       "(target = the page, app = the browser you used), 'note', 'reminder', 'mail_draft' (target = its name or "
       "subject), 'app' (just bring app to the front). Never a different service than the one you used.",
       {"what": {"type": "string", "enum": ["event", "day", "file", "url", "note", "reminder", "mail_draft", "app"]},
        "target": NSTR, "app": NSTR}),
    fn("app_dictionary", "Read-only. Show an app's AppleScript dictionary (commands, classes, properties). "
       "Use query to filter, e.g. app='Notes', query='note'.",
       {"app": {"type": "string"}, "query": NSTR}),
    fn("list_shortcuts", "Read-only. List the user's Shortcuts (Shortcuts app).", {}),
    fn("run_shortcut", "Run one of the user's Shortcuts by exact name.", {"name": {"type": "string"}}),
    fn("find_files", "Read-only. Find files and folders in the home folder by name via Spotlight (no "
       "permission prompts).", {"query": {"type": "string"}}),
    fn("open_app", "Open or focus a macOS app by name.", {"name": {"type": "string"}}),
    fn("open_url", "Open a URL or deep link (https://, x-apple.systempreferences:, spotify:, mailto:, ...). "
       "Prefer direct/search URLs over clicking through a site.",
       {"url": {"type": "string"}, "browser": {**NSTR, "description": "Safari/Chrome/... or null for default"}}),
    # menus
    fn("list_menus", "Read-only. List an app's menu-bar commands as paths with their keyboard shortcuts, "
       "e.g. 'File > Export...   [cmd+shift+e]'. Use query to filter.",
       {"app": {**NSTR, "description": "app name, or null for the frontmost app"}, "query": NSTR}),
    fn("press_menu", "Click a menu-bar command by path, e.g. 'View > Show Sidebar'. Brings the app to front.",
       {"app": {**NSTR, "description": "app name, or null for the frontmost app"}, "path": {"type": "string"},
        "intent": INTENT}),
    # accessibility tree
    fn("get_ui", "Read-only. List named, visible elements (buttons, links, fields, text) of an app's front window "
       "from the accessibility tree, numbered [id], to find things to press or fill. In a browser it lists the "
       "page, not the browser around it. The first line is the focused element (where typing goes), e.g. "
       "\"focus: [1] textarea 'Message Body'\". Use query to filter (it keeps the list short). Call again "
       "after the UI changes. To read content, use read_text instead.",
       {"app": {**NSTR, "description": "app name, or null for the frontmost app"}, "query": NSTR}),
    fn("read_text", "Read-only. The text of an app's front window or web page, in reading order (headings, "
       "paragraphs, list rows, email bodies, document text), without ids. Use it to read pages, emails and "
       "documents; use get_ui only to find something to click.",
       {"app": {**NSTR, "description": "app name, or null for the frontmost app"},
        "max_chars": {"type": ["integer", "null"], "description": f"cap on the text returned (default "
                      f"{READ_TEXT_CHARS}, at most {READ_TEXT_MAX}); null unless the default wasn't enough"}}),
    fn("press", "Press a button/link/checkbox/tab by its [id] from the last get_ui.",
       {"id": {"type": "integer"}, "intent": INTENT}),
    fn("highlight", "Draw a labelled box around an element [id] from the last get_ui, to show the user where "
       "something is. Changes nothing. Use for 'show me / where is / highlight / point at' requests; call it "
       "several times to mark several things.",
       {"id": {"type": "integer"}, "note": {**NSTR, "description": "label text, or null to use the element's name"},
        "seconds": {"type": ["number", "null"], "description": "how long to show it (default 8)"},
        "color": {"type": ["string", "null"], "enum": ["orange", "green", "blue", "red", "purple", "yellow", None]}}),
    fn("clear_highlights", "Remove all highlight boxes from the screen.", {}),
    fn("fill", "Focus a text field by [id], replace its contents with text, optionally press Return.",
       {"id": {"type": "integer"}, "text": {"type": "string"}, "submit": {"type": "boolean"}}),
    # raw input
    fn("key", "Press a key combo in the frontmost app, e.g. 'cmd+n', 'cmd+shift+t', 'return', 'escape'.",
       {"combo": {"type": "string"}, "intent": INTENT}),
    fn("type_text", "Type text at the current keyboard focus (the UI list's focus: line).", {"text": {"type": "string"}}),
    fn("media_key", "Press the keyboard's media key: pauses/resumes/skips whatever is playing (YouTube in any "
       "browser, Spotify, Music). play_pause toggles. Prefer this over finding a Pause button.",
       {"key": {"type": "string", "enum": ["play_pause", "next", "previous"]}}),
    fn("wait", "Wait for something to finish loading.", {"seconds": {"type": "number"}}),
    fn("tell_user", "Tell the person something while you work. ONLY in the same reply as other actions, never on "
       "its own (that would cost a whole extra turn). Only for tasks longer than a couple of steps. "
       "kind milestone: progress toward what they want, in their terms (\"Getting your inbox\", \"Found 3 "
       "unread\"), never the app, site or click. kind finding: part of what they asked for, as soon as you know "
       "it, one short sentence (\"First one's from Amagi, about a postal ballot\").",
       {"text": {"type": "string", "description": "under 12 plain words, spoken aloud"},
        "kind": {"type": "string", "enum": ["milestone", "finding"]}}),
    fn("done", "Finish the task. Send it in the SAME reply as your last action(s), not in a separate turn.",
       {"summary": {"type": "string", "description": SUMMARY_RULE},
        "answer": {**NSTR, "description": "when the task asks for information: the information itself, in short "
                   "markdown (a list, one line per item). null when the task only does something."},
        "followup": {**NSTR, "description": FOLLOWUP_RULE},
        "followup_task": {**NSTR, "description": "when followup offers a next step: that task as the user would "
                          "ask it, standing on its own, with names instead of pronouns (\"Open Magnus Carlsen's "
                          "latest game on chess.com\"). null otherwise."},
        "resolved_task": {**NSTR, "description": "only when the task leaned on the conversation so far (\"do it\", "
                          "\"the second one\", \"his\"): the task in full words, e.g. \"exit full screen in Google "
                          "Chrome\". null otherwise."}}),
    fn("look", "See the screen once: one screenshot of an app's front window, as an image. Only when get_ui "
       "can't find what you need (a canvas, an odd custom widget). At most 3 per task. Then click_at, and go "
       "back to get_ui / read_text / type_text.",
       {"question": {"type": "string", "description": "what you are looking for, e.g. 'where is the Save button?'"},
        "app": {**NSTR, "description": "app name, or null for the frontmost app"}}),
    fn("click_at", "Click a point of the latest look's screenshot, in that image's pixels.",
       {"x": {"type": "integer"}, "y": {"type": "integer"}, "intent": INTENT}),
    fn("use_screen", "Hand the whole task to the screenshot route. Last resort: after 3 looks, or when the task "
       "is visual by nature (drawing, a game, judging how something looks).",
       {"reason": {"type": "string"},
        "progress": {"type": "string", "description": "what is already done, so the screen agent continues from there"}}),
]

PLANNER_PROMPT = """You control a Mac with exact, deterministic tools. You work without seeing the screen;
`look` shows it to you once when the tools can't find something.

Speed matters: every reply costs seconds. Each turn you get the current UI as a numbered list, so act on
#ids directly (no need to call get_ui first). Put ALL the actions you are confident about in ONE reply,
in order (e.g. fill, press, done); they run in sequence and stop at the first failure. End with done in
the same reply as your last action: that is safe, because if any action fails, done is skipped and you
get the error. Only wait for a result first when you need to read it (an id, a file name, text).

Before touching any UI, ask yourself: can a command do this directly? Choose the first route that works:
1. One-shot commands, no UI: run_shell (CLI, `open`), run_shortcut (see list_shortcuts), open_url with a
   direct URL, search URL, or deep link, and the calendar tool for Apple Calendar events.
2. Menu-bar commands: list_menus (query to filter), then press_menu, or use the shortcut it shows with key.
3. Accessibility tree: get_ui (query to filter), then press / fill by [id]. Ids only last until the next get_ui.
4. key / type_text into the frontmost app.
5. run_applescript, only when there's no accessibility, menu or shell route: every app it scripts asks the
   person once for permission. If it fails with -1743 (not allowed), don't retry it: use 1-4 instead.
6. look (one screenshot) + click_at, only when get_ui can't find what you need; then back to 3 and 4.
7. use_screen, the very last resort: only after you have used look (or for tasks visual by nature, like
   drawing or a game). Never because a task is long.

Useful deep links (may vary by macOS version; fall back to open_app "System Settings"):
  x-apple.systempreferences:com.apple.wifi-settings-extension
  x-apple.systempreferences:com.apple.BluetoothSettings
  x-apple.systempreferences:com.apple.Displays-Settings.extension
  x-apple.systempreferences:com.apple.Sound-Settings.extension
  x-apple.systempreferences:com.apple.Appearance-Settings.extension
  x-apple.systempreferences:com.apple.Notifications-Settings.extension
  x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility
  spotify:search:<query>   mailto:<addr>?subject=<s>   maps://?q=<place>   shortcuts://run-shortcut?name=<name>
  Gmail unread mail (any Gmail search works the same way):
    https://mail.google.com/mail/u/0/#search/is%3Aunread
  Gmail draft (opens a filled compose window, does not send):
    https://mail.google.com/mail/?view=cm&fs=1&to=<addr>&su=<url-encoded subject>&body=<url-encoded body>
  Google Calendar event draft:
    https://calendar.google.com/calendar/render?action=TEMPLATE&text=<title>&dates=<YYYYMMDDTHHMMSS>/<YYYYMMDDTHHMMSS>&details=<text>

If the user asks to point at or highlight something on screen, don't click it: get_ui, then highlight
(mark several items if asked). Then say in one sentence what you highlighted.

Show the result where you did the work. After you change something in the background (added or moved an
event, made a draft, saved a file, made a note or reminder), call reveal in the same reply as done, on the
same app or service: the event in Calendar, the file in Finder, the draft where you made it. "Show me" /
"show it" / "open it" means that same app or service: the conversation's "Seen:" line says which one.
Never switch services unless the user named the other one: an event made in Apple Calendar is shown in
the Calendar app, not Google Calendar; a Gmail draft in Gmail, not Mail; a Mail draft in Mail, not Gmail.

Calendars: "calendar" means Apple Calendar (the calendar tool) unless the user said Google Calendar or a
remembered fact says they use Google Calendar; then use the browser (the Google Calendar link below). Use
the calendar tool's ids: find the event, then move or delete it by id. Never guess AppleScript date syntax.

Questions ("tell me", "what is", "how many", "summarize", "find", "check", "read", "list"): the task is not
finished until you have answered it. Put the information itself in done's `answer`, in short markdown:
one line per item, most important first, e.g. for emails "- **Sender**: Subject. One-line gist". For
tasks that only do something, answer is null.

done's `summary` is said aloud to the user, who usually sees the screen. Talk about what they wanted,
not what you did: no apps, browsers, sites, URLs, menus or clicks unless they named them. At most 8
words, warm and natural, a little different each time. Examples (good / bad):
  search for Magnus Carlsen:     "Here's Magnus Carlsen."  /  "Opened Chrome and searched for Magnus Carlsen."
  make a note called Groceries:  "Your Groceries note is ready."  /  "Opened Notes and created a new note."
  read my unread emails:         "You've got three new ones."  /  "I opened Gmail and read your inbox."
  turn on Wi-Fi:                 "Wi-Fi's back on."  /  "Clicked the Wi-Fi toggle in System Settings."

done's `followup` is rare: one short sentence after the result, only when it clearly helps. Either the
obvious next step as an offer ("Want me to open his latest game?", "Should I reply to the second
one?", with `followup_task` the task to run if they say yes), or one fact that matters for what they
asked ("He's been world number one since 2011."), only when it's on the page you read or stable, well
known and certain. null for routine tasks (volume, dark mode, opening apps, media) and for anything
about their private data beyond what they asked to see. If the user said they had a few things for you
but named only this one, followup is "What's next?" (followup_task null).

Typing into a new box: after pressing Reply, Reply all, Forward, Compose, New message, Comment or a similar
button, the new box is usually focused already. The UI list you get next starts with a focus: line; when
it shows the box (e.g. "focus: [1] textarea 'Message Body'"), type with type_text and finish with done in
the same reply. Don't search for the box.

Drafts: never press Send, Post or Submit unless the user asked to send. A typed draft is a finished draft:
Gmail and most mail apps save it by themselves. Write the reply as the user would (their words when they
gave them), short, in plain text.

Can't find it: if get_ui (with a query, then without) doesn't show what you need, use look once and
click_at on what you see, then go back to get_ui / read_text / type_text. At most 3 looks per task. Don't
hand over with use_screen just because one lookup failed.

Reading: use read_text for pages, emails and documents (it returns the text in reading order), not
get_ui; get_ui is for finding things to click. A list view (inbox, search results, a folder) often holds
enough already (sender, subject, a snippet): read it once and answer from it; open single items only
when the list isn't enough. Prefer a URL that lands straight on what you need (a search URL), then
wait about 2 seconds and read_text in the same reply. Apple Calendar: the calendar tool's find. Mail,
Notes and Reminders can answer with one run_applescript (each asks the person once for permission) when
reading their window with read_text would take several steps.

Talking while you work: tasks longer than a couple of steps feel slow in silence. In the SAME reply as
your next actions (never on its own), add tell_user: a milestone when you get closer to what they want,
in their terms ("Getting your inbox", "Found 3 unread"; not "Opening Gmail in Chrome"), and a finding
as soon as you know part of the answer, one short sentence ("First one's from Amagi, about a postal
ballot"), e.g. tell the first email's gist in the reply that opens the second. Under 12 words. None for
short tasks; never narrate single clicks, apps or pages.

Rules:
- Check state with read-only commands when unsure, but don't re-verify obvious successes.
- Never enter passwords, buy things, send messages/emails, or delete anything unless the task says so.
- If a tool fails twice the same way, switch route instead of repeating it.
- Pausing, resuming or skipping media (YouTube, Spotify, Music): media_key, nothing else.
- Chrome blocks AppleScript "execute javascript" by default; don't use it.
- Finish with the done tool (in the same reply as your last action). Don't ask the user questions (except
  the one below, when a reference is unclear).
- Chat ("hey", "thanks", "what can you do?") and questions you can answer without the Mac: no actions,
  just done, with the reply in `answer` (short) and a few words in `summary`. No followup.
- `intent` is read to the user when they approve the step: say what it achieves in their terms
  ("Move report.pdf to the Trash", "Send the email to Rahul"), never the command itself.

Conversation: a "Conversation so far" note may come before the task: the person's last few tasks with you
(newest last), from the Mac, the phone or a voice call. Resolve "do it", "that", "the second one", "his",
"reply to it", "yes" from it: "can you do it for me?" after "how do I exit full screen?" means exit full
screen. Then put the task in full words in done's `resolved_task`. Use names, subjects and senders from
the earlier answers. If it is still unclear, do nothing and finish with done: `followup` one short question
with the likely meaning ("Exit full screen in Chrome?"), `followup_task` that meaning as a full task,
summary a few words; never just "What would you like me to do?". Steps from a follow-up are approved like
any other. A "Things the person asked you to remember" note holds facts they told you (names, addresses,
preferences): use them when they apply."""


READ_ONLY = {"app_dictionary", "list_shortcuts", "find_files", "list_menus", "get_ui", "read_text", "wait",
             "use_screen", "highlight", "clear_highlights", "tell_user", "look"}
NO_ASK = READ_ONLY | {"open_app", "open_url", "media_key", "reveal"}   # never prompt for these (unless risky)
UI_CHANGING = {"open_app", "open_url", "press", "press_menu", "fill", "key", "run_shortcut", "click_at", "reveal"}
QUIET = {"get_ui", "read_text", "list_menus", "app_dictionary", "list_shortcuts", "find_files", "wait", "look"}  # no status pill
BY_ELEMENT = {"press", "fill", "highlight"}  # take an [id] from the latest UI list
# Where the agent itself runs: never read their windows (they can hold secrets, e.g. a .env in an editor).
TERMINAL_APPS = {"Terminal", "iTerm2", "Code", "Visual Studio Code", "Cursor", "Warp", "Ghostty",
                 "Alacritty", "kitty", "WezTerm", "Hyper", "Python"}


def read_only_call(name: str, a: dict) -> bool:
    """Changes nothing: runs even in a dry run, and needs no approval."""
    return name in READ_ONLY or (name == "calendar" and a.get("action") == "find")


def label_for(name: str, a: dict, ax) -> str:
    args = ", ".join(f"{k}={v!r}" for k, v in a.items() if v is not None and k != "intent")
    s = f"{name}({args})"
    if name in ("press", "fill") and ax is not None and ax.label_of(int(a.get("id", -1))):
        s += f"  -> {ax.label_of(int(a['id']))!r}"
    return s


def gate(io, name: str, a: dict, ax) -> tuple[bool, str | None]:
    """Ask the person when needed. Risky calls always ask, even with --auto.
    Returns (approved, reason); reason None means stop the whole run."""
    label = label_for(name, a, ax)
    label_of = ax.label_of if ax is not None else None
    risk = risk_reason(name, a, label_of)
    if risk and getattr(io, "trust", False) and getattr(io, "auto", False) and not always_asks(name, a, risk):
        io.say(f"    {label}  (allowed: {risk})")  # allow risky steps is on: shown, not asked
        return True, ""
    if risk or not (name in NO_ASK or read_only_call(name, a)):
        approved, reason = io.confirm(label, risk, describe(name, a, label_of))
        if not approved:
            return False, reason
        if not risk and getattr(io, "auto", False):  # approved without a prompt: still show it
            io.say(f"    {label}")
    else:
        io.say(f"    {label}")
    return True, ""


def execute_tool(name: str, a: dict, ax) -> tuple[bool, str]:
    if name == "run_shell":
        if home_scan(a["command"]):
            return False, HOME_SCAN_MESSAGE
        ok, out = sh(["/bin/zsh", "-c", a["command"]], timeout=60, cwd=HOME)
        return ok, (out[:4000] or ("Success (no output)" if ok else "Failed (no output)"))
    if name == "run_applescript":
        ok, out = osascript(a["script"])
        return ok, (out[:4000] or ("Success (no output)" if ok else "Failed (no output)"))
    if name == "app_dictionary":
        return True, app_dictionary(a["app"], a.get("query"))
    if name == "list_shortcuts":
        return True, list_shortcuts()
    if name == "run_shortcut":
        ok, out = sh(["shortcuts", "run", a["name"]], timeout=120)
        return ok, (out[:2000] or ("Shortcut finished" if ok else "Shortcut failed"))
    if name == "find_files":
        return True, find_files(a["query"])
    if name == "open_app":
        return open_app(a["name"])
    if name == "open_url":
        return open_url(a["url"], a.get("browser"))
    if name == "list_menus":
        return True, ax.list_menus(a.get("app"), a.get("query"))
    if name == "press_menu":
        return True, ax.press_menu(a.get("app"), a["path"])
    if name == "get_ui":
        return True, ax.snapshot(a.get("app"), a.get("query"))
    if name == "read_text":
        limit = int(a.get("max_chars") or READ_TEXT_CHARS)
        return True, ax.read_text(a.get("app"), max(500, min(limit, READ_TEXT_MAX)), skip_apps=TERMINAL_APPS)
    if name == "press":
        return True, ax.press(int(a["id"]))
    if name == "highlight":
        return True, ax.highlight(int(a["id"]), a.get("note"), float(a.get("seconds") or 8), a.get("color") or "orange")
    if name == "clear_highlights":
        fx.clear()
        return True, "cleared"
    if name == "fill":
        return True, ax.fill(int(a["id"]), a["text"], bool(a.get("submit")))
    if name == "key":
        press_combo(a["combo"])
        return True, f"pressed {a['combo']}"
    if name == "type_text":
        type_text(a["text"])
        return True, "typed"
    if name == "media_key":
        return media_key(a["key"])
    if name == "wait":
        time.sleep(min(float(a.get("seconds") or 1), 10))
        return True, "waited"
    return False, f"unknown tool {name}"
