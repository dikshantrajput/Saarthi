# Saarthi

A macOS agent that does what you ask in plain words, using the cheapest reliable route first.
Screenshots and mouse clicks are the last resort, not the default.

| Route | What it uses | AI? | Typical time |
|---|---|---|---|
| 1. rules | fixed phrases → `open`, AppleScript, `pmset` | no | milliseconds |
| 2. recipes | replays a run you confirmed worked | no | about a second |
| 3. planner | shell, AppleScript, Shortcuts, deep links, menu bar, accessibility tree; at most 3 single looks at the screen | yes, screenshots only when stuck | 5–30 s |
| 4. screen | screenshots plus mouse and keyboard (OpenAI or Claude computer use) | yes | 30 s or more |

Each route hands over to the next only when it can't do the job.

Inside the planner, accessibility comes first. In browsers and Electron apps `get_ui` lists the
page, not the browser around it, and its first line is the focused element
(`focus: [1] textarea 'Message Body'`), so after pressing Reply or Compose the planner types
straight into the box. When accessibility really can't see a target (a canvas, an odd custom
widget), the planner uses `look`: one screenshot of the front window, sent to the same model as an
image. Then it uses `click_at` on a point of that image and goes back to accessibility. A task
gets at most 3 looks, and they count as screenshots in the receipt. Handing the whole task to the
screen route (`use_screen`) is the last resort: after 3 looks, or for tasks that are visual by
nature (drawing, games).

## Install

Requires macOS and Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .            # extras: [remote] QR code for pairing, [claude] Claude screen route, [dev] ruff
```

Open a new terminal later? Run `source .venv/bin/activate` in the project folder first, or call
`.venv/bin/saarthi` directly.

Then put your settings in a `.env` file in the project folder (see [Configuration](#configuration)).

Give the app you run it from (Terminal, iTerm, VS Code) these permissions in
**System Settings → Privacy & Security**, then restart that app:

- **Accessibility**: to read UI elements and send clicks and keys. Without it, input is silently ignored.
- **Screen Recording**: only needed for the screen route.

## Use

```bash
saarthi "open safari"                                   # rule, no AI
saarthi "volume 30"
saarthi --auto "make a note called Groceries with milk and eggs"
saarthi --dry-run "turn on do not disturb"              # shows the plan, changes nothing
saarthi --mode screen "add a meeting today at 12"       # Fast (default), Show me or Screen control
saarthi --screen-only "draw a cat in excalidraw"        # straight to screenshots
saarthi --screen claude "..."                           # Claude computer use for the screen route
saarthi-report                                          # pass rate, time and cost per route and model
```

Without `--auto`, every action that changes something asks first. Each question comes as a plain
sentence ("Send the email to Rahul with report.pdf attached?") above the exact call. Some actions
ask even with `--auto`, and need an explicit `y`:
- destructive-looking commands (`rm`, `sudo`, `send`, `delete`, ...)
- buttons and menus named like Delete, Send, Buy, Sign Out
- delete key combos

Run `saarthi --help` for every option.

### Modes

How a task is done, set in the Mac app (Settings → General → How Saarthi works), per phone, or with `--mode`:
- **Fast** (default): works in the background, then shows the result where the work was done (the new event
  opens in Calendar.app: "Added — 12:00 today."). Some apps ask once for permission to be controlled.
- **Show me**: does it in the app in front of you, the overlay cursor moving to each button first.
- **Screen control**: screenshots and the real mouse. No app permissions, works in any app, slower and
  costs more. Recommended on the phone: every step shows up there with the click marked.

Say "use the screen", "show me how" or "do it quickly" in a task to override the mode for that task.
"Show it to me" opens the last result in the same app. A plain "add it to my calendar" asks once whether
you mean Apple or Google Calendar and remembers the answer. Details: [docs/mac-app.md](docs/mac-app.md#how-saarthi-works-fast-show-me-screen-control).

### Menu-bar app

`scripts/build_app.sh` builds **Saarthi** (`dist/Saarthi.app` and `dist/Saarthi.dmg`), a menu-bar app on this engine with
- a hotkey (⌥Space)
- a result card: the answer, Copy and Speak, errors with one fix, and a receipt (route, time, model calls)
- the steps in plain words ("Reading the first email"), with the raw log under Details
- approval cards
- a Stop button

It bundles its own Python, so it needs no setup beyond the macOS permissions. Building, signing,
and opening an unsigned download are covered in [docs/mac-app.md](docs/mac-app.md).

### Voice

In the menu-bar app, **hold ⌥Space and speak**; let go to send. On the phone, tap 🎤. English, Hindi
and Hinglish all work, and names you list in Settings stay spelled exactly.
- **A task** you say appears in the task box for 3 seconds before it runs, so you can cancel a misheard one.
- **"Stop"** (or "ruko", "bas") stops a running task.
- **"Yes" / "no"** (or "haan", "nahi") answer *safe* approval questions. **Risky steps never take a
  spoken answer: they need a click or a tap**, so a TV or a stray "yes" can't delete or send anything.
  The engine enforces this, not just the buttons.
- **Spoken replies:** Saarthi talks about what you wanted, never how: no app, browser, site, URL,
  menu or click unless you named it. "search for Magnus Carlsen" gets "Here's Magnus Carlsen.", not
  "Opened Chrome and searched…". By default it says approval questions, errors, and answers to
  questions (the first few items, then "the rest is on screen"), and replies in full. For something
  you can see (a search, the volume, dark mode) the screen is the answer: typed at the Mac, you get a
  chime and the result on screen; asked by voice, from the phone, or after a task over 10 seconds,
  a few words ("Turned it all the way up.", "Dark mode's off."). A reply or answer opens the popover
  on it; other results show briefly in the floating strip. Never the log. *After every task* and *never* are in Settings → Voice
  (and at the bottom of the phone page). In the Mac app, replies are said in the same OpenAI voice as
  Live (`gpt-4o-mini-tts`, about $0.015 a minute of speech) or, in Settings → Voice → *Speaking voice*,
  the Mac's own voice (free, offline; Indian English when there is one). The phone uses its own voice.
  There's a mute toggle.

**While a task runs** Saarthi talks a little, so a long task feels short. Setting: *Talk while
working* (Settings → Voice, and on the phone page):
- **At once:** a chime, plus "Sure.", "On it." or "Okay." when you asked by voice (typed: chime
  only). Nothing at all for a task that ends in about a second (a shortcut rule or a saved recipe):
  the result line is enough.
- **Progress toward what you asked, never steps:** "Getting your inbox", "Found 3 unread", at most
  one every 10 seconds, none in the first 6 seconds (a short task gets the chime and the result
  only). Steps like "Opening … in Google Chrome" stay in the on-screen step list and are never said.
- **Findings as they come:** "First one's from Amagi, about a postal ballot", while it opens the
  second email. They also fill the result card as they arrive.
- **Waits:** once, when a step runs over 6 seconds, a line about the goal ("Still getting your
  inbox…", or "Still on it."), and once, at 30 seconds, "This one's taking a bit; I'll tell you
  when it's done".
- **The end:** only what it hasn't said yet ("That's all three; the full text is on screen"). A
  notification too, if you've moved to another app.
- **Silent** (shown, not said) while you talk, and while another app is using the mic (a Meet or
  Zoom call). A new task, Stop or Esc drops anything waiting.
- **Chatty:** a milestone about every 6 seconds. **Quiet:** only approvals, errors and the result.
  A task from the phone uses the chatty timing at *Normal*: you can't see the Mac.

**After a task**, now and then, one short line that helps (setting *Follow-ups*: on, offers only,
off; default on):
- an offer of the obvious next step, "Want me to open his latest game?", or one fact that matters,
  "He's been world number one since 2011." Facts only from the page it read, or stable and well
  known. Never after routine tasks (volume, dark mode, opening an app, media), never twice for one
  task, and not when you've just asked for something else.
- it comes in the planner's same `done` reply (no extra model call); shortcut rules and recipes
  have none, except "What's next?" when you said you had a few things and one is done.
- it's said after a short pause and shown under the result. **To accept an offer**, say "yes" or
  "sure": after a task you asked by voice, the mic stays open about 5 seconds (nothing is sent if
  you don't speak); in a live call it's already listening; typed, click **Yes, do it**. The offered
  task then runs like any other, with the same approvals: a risky step still needs a click.

**Casual speech hits the fast path.** The polite words around a command ("Hey Saarthi, can you help
me with a few things like…", "for me", "thanks") are dropped before the shortcut rules look at it,
so "Hey Sathi, can you help me in few things like open a browser window and then search for Magnus
Carlsen" is a Google search in about a millisecond, with no model call. "search for X", "google X"
and "open a browser and search for X" are rules; "search my files for the report" still goes to the
AI.

One narrator in the engine (`saarthi/narrator.py`) decides all of this; the Mac app, the phone page
and live voice only say or show its lines. The planner states milestones and findings with a
`tell_user` tool sent in the same reply as its actions, so it adds no model calls, only a few output
tokens. `python scripts/narration_check.py` walks the scenarios with no API calls.

Speech to text is OpenAI `gpt-transcribe` on the Mac: **$0.0045 a minute of speech** (about 27 cents an
hour; a 3-second command costs $0.0002). The phone uploads its recording to the Mac, so the API key
never leaves it. The Mac app can use Apple's on-device recognizer instead: free and private, but one
language at a time. Details: [docs/mac-app.md](docs/mac-app.md#voice), [docs/remote.md](docs/remote.md#voice).

### Live voice

A conversation with Saarthi, like a voice assistant: interrupt it, ask follow-ups ("read the second one
again", "reply to that one saying I'll be there"), change your mind mid-task. Saarthi's own engine still
does the work on the Mac; the voice model only talks. It hands the engine tasks in full words when it
can, and passes a follow-up like "reply to that one" as said when it can't: the engine keeps the same
conversation (see [Follow-ups and memory](#follow-ups-and-memory)).
- **Start it:** click **〰 Live** in the popover, or press **⌥⇧Space** (Settings → Live). On the phone,
  tap **〰 Live**. Press again, or **Hang up**, to end it. It also hangs up after a minute of quiet.
  Push to talk stays as it is: live is the opt-in, dearer mode.
- **While live:** a floating pill shows *listening / thinking / working on the task / speaking / waiting
  for your tap*, with mute and hang up. The popover shows what both of you said.
- **Interrupting** ("wait", "ruko", "no no") only stops the voice. **"Stop"** or **"cancel"** stops the task.
- **The tap rule:** risky steps (send, delete, …) are read out, but saying "yes" can't approve them:
  "this one needs a tap; it's on your screen". The engine refuses a spoken answer itself.
- **One call at a time:** starting live on the phone ends it on the Mac, and the other way round.
- **Cost:** OpenAI Realtime, `gpt-realtime-2.1-mini` by default: about **2–4 cents a minute** of
  conversation; `gpt-realtime-2.1` (Settings → Live) about 7–12 cents. The popover shows this call and
  today. A daily cap (30 minutes by default) ends the call politely.
- **Privacy:** the mic is open only during a call (the pill and macOS's mic indicator show it). Nothing
  is recorded to disk; `runs/live_usage.jsonl` keeps minutes and cost only. Your speech goes to OpenAI.

Details: [docs/mac-app.md](docs/mac-app.md#live-voice), [docs/remote.md](docs/remote.md#live-voice).

### Follow-ups and memory

Saarthi keeps the **conversation**: the last few tasks, so you can follow up without repeating yourself.
- "how do I exit full screen?" → the answer. Then "can you do it for me?" → it exits full screen.
- "read my first 3 unread emails", then "reply to the second one saying I'll call tomorrow".
- "volume to 40", then "a little more" (50), "again" (60), "undo". The same for brightness. These redo the
  last fixed-phrase command instantly, with no AI.
- "yes" / "sure" accepts the last offer ("Want me to open his latest game?").
- It's one conversation for the popover, push to talk, live voice and the phone: start on the Mac and say
  "and send it to Rahul" on the phone ten minutes later.
- A follow-up shows what it was taken to mean under your words ("→ exit full screen"), and the run's
  `summary.json` records it as `resolved_task`. If it's still unclear, Saarthi asks one short question
  with the likely meaning ("Exit full screen in Chrome?"); "yes" runs it.
- Memory never skips safety: "delete them" still asks before deleting.
- **How long:** the last 6 tasks, gone after 30 minutes without a task. Say **"new conversation"**,
  **"forget that"** or **"start over"**, or press **New conversation** in the popover, Settings → Memory, or
  on the phone. It's held in memory only: nothing from it is written to disk (run logs are unchanged).
- **Cost:** a task gets a short "Conversation so far" note before it, only while a conversation is going:
  about 100 tokens after one task, 200–400 after a few, at most about 1,500. No extra model calls.

**Remembered facts** are only what you ask for: "remember that Rahul is rahul@example.com", "remember I use
the Primary inbox". "What do you remember?" lists them; "forget that Rahul…" removes one; Settings →
Memory (Mac) and Memory (phone) show and edit the list. Saarthi never saves anything on its own, and it
refuses passwords, codes and card numbers. They're kept in `~/.config/saarthi/memory.json` (mode 600, this
Mac only; `SAARTHI_CONFIG_DIR` moves it), and the AI gets them with tasks they relate to.

### Remote control from your phone

`saarthi serve --tailscale` gives your phone a control page, from anywhere, over your private Tailscale network:
- type or speak a task (the Mac transcribes it)
- watch the screen
- approve risky steps
- press **STOP**
- pick a mode for the phone (Screen control shows every step as a marked screenshot)

To try it at home first, `saarthi serve --lan` works on the same Wi-Fi with no setup.

**Full guide:** [docs/remote.md](docs/remote.md). It covers Tailscale setup, pairing, an end-to-end
test checklist, security, and troubleshooting.

### Configuration

saarthi reads a `.env` file from the current folder or a parent folder. Variables already set in
your shell override it, and command-line flags override both. `.env` is git-ignored. Commit a copy
with the values blanked as `.env.example`.

```bash
# .env
OPENAI_API_KEY=sk-...                # required for the planner and the OpenAI screen route
OPENAI_MODEL=gpt-6.1-terra           # default
SAARTHI_EFFORT=low                  # planner reasoning effort: low | medium | high
SAARTHI_SCREEN=openai               # screen route backend: openai | claude
ANTHROPIC_API_KEY=                   # only for SAARTHI_SCREEN=claude (or run `ant auth login`)
SAARTHI_CLAUDE_MODEL=claude-opus-5-5
SAARTHI_RUNS=runs                   # where logs, results.jsonl and recipes.json go
SAARTHI_OVERLAY=1                   # 0 turns off the on-screen trail and highlights
SAARTHI_PORT=8765                   # saarthi serve: local port
SAARTHI_NTFY_URL=                   # saarthi serve: optional push alerts, https://ntfy.sh/<random-topic>
SAARTHI_CONFIG_DIR=~/.config/saarthi   # where paired-phone sessions are kept
SAARTHI_API_TIMEOUT=90              # seconds per model call before retrying
SAARTHI_REVIEW=0                    # 1 = ask "did it work?" after each task
SAARTHI_STT_MODEL=gpt-transcribe     # speech to text for voice (phone and app)
SAARTHI_VOICE_WORDS=                # names transcription must keep exact: "Rahul, report.pdf, Mummy"
SAARTHI_LIVE_MODEL=gpt-realtime-2.1-mini   # saarthi serve: live voice model (the app has a setting)
SAARTHI_LIVE_VOICE=marin             # saarthi serve: live voice
SAARTHI_LIVE_CAP_MIN=30              # saarthi serve: live minutes per day, Mac and phone together
```

Voice usage (seconds, model, estimated cost, never what was said) goes to `runs/voice_usage.jsonl`.

### Recipes

When the planner finishes a task, the steps it ran are saved to `runs/recipes.json` (not when the
task asked for information: see [Answers](#answers)). The next time
you ask the same task, word for word, they replay with no model call:
- **Safety:** each step goes through the same confirmation gate.
- **Elements:** buttons and fields are found again by their label, since element ids change every run.
- **Failures:** a recipe that fails is deleted, and the planner makes a fresh one.

To delete one yourself: `saarthi --forget "the task"`. To be asked "did it work?" after each task,
and save recipes only for runs you confirm, use `--review` or `SAARTHI_REVIEW=1`.

### Logs

Each run writes `runs/<timestamp>/`:
- `actions.jsonl` with every action, its result and timing
- `summary.json`
- for the screen route, `step_NNN.png` screenshots marked with where it clicked

`runs/results.jsonl` keeps one line per run. Set `--runs-dir` or `SAARTHI_RUNS` to store them elsewhere.

### Visual overlay

The agent shows its moves on screen:
- mouse movement with a trail
- click ripples
- highlight boxes
- a status pill

These draw in a click-through window that screenshots don't capture. Disable it with `SAARTHI_OVERLAY=0`.

### When something goes wrong

Errors end with one sentence saying what to do, not a stack trace:
- API key problems, unknown models, missing credits and network failures
- missing permissions
- a locked screen

Network hiccups, rate limits and server errors are retried 3 times first.
[docs/troubleshooting.md](docs/troubleshooting.md) lists every message, what causes it, and how
each kind of failure is handled.

## Answers

A task that asks for something ("read my first 3 unread emails and tell me", "what's on my calendar
today", "summarize this page") ends with the **answer itself**, not just "done": a short markdown list
in the menu-bar app's result card, on the phone, after `Answer:` in the terminal, and in
`results.jsonl` (`answer`). The planner reads pages, emails and documents with `read_text` (the
window's text in reading order) instead of long element lists, so such a task usually takes 2–4 model
calls. If a question task finishes without an answer, the log says so (`[planner] warning: ...`); it
isn't retried. Runs that answered a question are not saved as recipes: replaying the clicks can't
answer again.

## How the planner stays fast

- The current window's element list goes with the task, so the model can act right away.
- It sends all its actions plus `done` in one reply. They run in order and stop at the first failure.
- An element list is sent again only after something changed, and only if it differs from the last one.
- It runs at low reasoning effort by default (`--effort` to change), since most planner steps are
  simple tool choices.
- Reading content goes through `read_text` (plain text, no ids, 4000 characters by default, at most
  8000); `get_ui` element lists are only for finding things to click.
- The planner sends the conversation itself instead of keeping it on the server, so older bulky
  outputs shrink. The newest page text and UI list stay whole. Older ones keep their first 300
  characters ("trimmed; read again if needed"), and older screenshots aren't sent again. On a replay
  of a Gmail reply task this halved the conversation tokens (`python scripts/replay_run.py`).
- An element that went stale while a page re-rendered is found again by its name and role, once,
  inside `press`/`fill`. That saves the model a round trip.

## Project layout

```
saarthi/
  cli.py            entry point (`saarthi`, `saarthi serve`, `saarthi bridge`)
  bridge.py         `saarthi bridge`: JSON-lines engine for the menu-bar app (BridgeIO)
  pipeline.py       the route chain: rules -> recipes -> planner -> screen
  conversation.py   short-term conversation: recent turns, follow-up detection, the planner's note
  memory.py         remembered facts ("remember that ..."), secret refusal, memory.json
  errors.py         plain-language error messages, timeouts, permission checks
  rules.py          route 1: fixed phrases
  recipes.py        route 2: save and replay confirmed runs
  planner.py        route 3: the tool-calling loop
  tools.py          planner tool schemas, prompt, safety gate, execution
  screen_openai.py  route 4 with OpenAI computer use
  screen_claude.py  route 4 with Claude computer use
  accessibility.py  accessibility tree and menu bar
  macos.py          shell, AppleScript, open, Spotlight, Shortcuts, sdef
  safety.py         what always needs a human yes
  intents.py        approval questions in plain words ("Send the email to Rahul?")
  voice.py          speech to text, the yes/no/stop words, what gets spoken
  live.py           live voice: the Realtime session, tool calls, engine notes, one call, cost and cap
  narrator.py       what's said while a task runs: acknowledgement, milestones, findings, final line
  keyboard.py       key names, typing, Accessibility permission check
  screen.py         capture and coordinate mapping, scroll clamp, the don't-retype check
  look.py           the planner's look (one screenshot) and click_at
  console.py        terminal I/O (swap it out for a remote front end)
  runlog.py         run logs and results.jsonl
  report.py         saarthi-report
  overlay.py        on-screen drawing (separate AppKit process)
  overlay_client.py talks to the overlay
  remote/
    server.py       `saarthi serve`: HTTP API, pairing, event stream, live view
    session.py      phone-side approvals, Stop, one-task-at-a-time runner
    auth.py         one-time pairing codes and hashed sessions
    system.py       keep-awake, Tailscale, ntfy alerts, screenshots
    static/         the phone page (plain HTML/CSS/JS, no build step)
macapp/             the menu-bar app (SwiftUI, Swift package; built by scripts/build_app.sh)
scripts/            build_app.sh: .app + .dmg with bundled Python, signing; voice_check.py: real-audio transcription check; live_check.py: live-voice scenarios against the real Realtime API; narration_check.py: what's said during tasks (no API)
docs/               mac-app.md (menu-bar app), remote.md (phone control), troubleshooting.md (every error)
site/               the landing page (static; see site/README.md)
tests/              unit tests; no API calls, nothing touches the Mac (remote tests use a local server)
```

## Website

The landing page is in [site/](site/): static HTML, CSS and JS, no build step. Preview it with
`cd site && python3 -m http.server 4173`, then open http://127.0.0.1:4173. Deploying, the domain and the
download link are in [site/README.md](site/README.md); the videos to record are in
[site/VIDEOS.md](site/VIDEOS.md).

## Development

```bash
pip install -e ".[dev]"
python -m unittest discover -s tests -v
ruff check saarthi tests
```
