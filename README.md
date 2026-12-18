# Saarthi

**Say it. Saarthi does it.**

Ask out loud or type it, and Saarthi gets the job done in your Mac apps, checking with you before
anything risky. Free, open source, and you can run it from your phone too.

An open-source alternative to OpenAI's Skydive: no ChatGPT plan needed, it runs on your own API key.

[![CI](https://github.com/dikshantrajput/Saarthi/actions/workflows/ci.yml/badge.svg)](https://github.com/dikshantrajput/Saarthi/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![macOS 13+ · Apple Silicon](https://img.shields.io/badge/macOS-13%2B%20·%20Apple%20Silicon-lightgrey)

![Saarthi's menu-bar popover: "Draft an email to Priya and attach the final report", with the steps it took and the finished draft waiting in the mail app](site/assets/voice-demo/draft-poster.webp)

**[Download for Mac](https://github.com/dikshantrajput/Saarthi/releases/latest/download/Saarthi.dmg)** ·
[Get started](#get-started) · [Mac app guide](docs/mac-app.md) · [Phone remote](docs/remote.md) ·
[Troubleshooting](docs/troubleshooting.md)

## What it does

- **Press ⌥ Space and ask.** "Add a design review tomorrow at noon." "Reply to Priya that Friday works."
  "Volume to forty." Hold the keys to speak instead: English, Hindi and Hinglish.
- **It answers, not just clicks.** "Read my three unread emails" ends with a short summary of them.
- **Cheapest route first.** Fixed commands and tasks you've done before run instantly with no AI. Screenshots
  are the last resort, so most tasks are fast and cost a fraction of a cent.
- **You stay in charge.** Sending, deleting, buying, `rm` and `sudo` always wait for your click or tap. A
  spoken "yes" doesn't count. Press Stop, or say "stop", at any time.
- **From your phone.** Pair a phone over Tailscale to give your Mac tasks, watch its screen and approve
  steps from anywhere.
- **Live voice.** Have a conversation: interrupt, ask follow-ups, change your mind mid-task.

## Get started

**You need:** a Mac with Apple Silicon (M1 or later) on macOS 13 or later, and an
[OpenAI API key](https://platform.openai.com/api-keys). Saarthi is free; you pay OpenAI for what you use
(see [What it costs](#what-it-costs)).

1. **Download** [Saarthi.dmg](https://github.com/dikshantrajput/Saarthi/releases/latest/download/Saarthi.dmg),
   open it, and drag **Saarthi** to **Applications**.
2. **Open it, and allow it once.** The app isn't signed with an Apple Developer ID or notarized yet,
   so the first time you open it macOS blocks it ("Apple could not verify Saarthi is free of malware").
   This happens only once:
   1. Click **Done** (not Move to Trash).
   2. Open **System Settings → Privacy & Security**, scroll down to **Security**, and click
      **Open Anyway** next to the Saarthi message.
   3. Enter your password, then click **Open Anyway** again.

   Or, in Terminal: `xattr -dr com.apple.quarantine /Applications/Saarthi.app`. Only do this for a
   copy downloaded from this repo's [Releases](https://github.com/dikshantrajput/Saarthi/releases).
   ([More detail](docs/mac-app.md#for-testers-opening-an-unsigned-download))
3. **Set up.** A window lists the permissions. Turn on **Accessibility** (needed for every task), and
   **Screen Recording** and **Microphone** if you want screen control and voice, and turn on **Full Disk Access**
   (one switch for every folder, so tasks never stop to ask; macOS doesn't let apps ask for it, so setup
   opens the right page). If you'd rather not, **Allow just Desktop, Documents and Downloads** asks about
   those three at once instead. Each line turns green as you go.
4. **Add your OpenAI key** when it asks. It's kept in your Mac's Keychain.
5. **Try it.** Press **⌥ Space** and type `volume 30`, then `what's on my calendar today`.

Optional: [pair your phone](docs/remote.md). Prefer the terminal? See
[Run from source](#run-from-source-command-line).

## What it costs

- **Saarthi:** free and open source. Bring your own OpenAI API key: no subscription, no markup, you
  pay OpenAI directly for what you use.
- **Fixed commands and saved tasks** ("volume 30", "open Safari", a task you confirmed before): no AI,
  nothing to pay.
- **Voice commands:** about $0.0002 for a 3-second command. Apple's on-device recognizer is free.
- **Live voice:** about 2–4 cents a minute, with a daily limit (30 minutes by default).
- **Other tasks** use the planner model; `saarthi-report` shows what yours cost, per route and model.

Set a monthly spending limit in OpenAI's billing settings before leaving it running.

## Privacy

There's no Saarthi server, account or analytics. Your task, and what's in the window it's working on, go
to the AI model you chose. A screenshot goes only when it has to look ([why](#screenshots-only-when-needed)), never on every step. Password fields are never read.
The phone remote only works over your own private Tailscale network
([how it's secured](docs/remote.md#security)). To report a security problem, see [SECURITY.md](SECURITY.md).

## How it works

Saarthi tries the cheapest reliable route first. Each route hands over to the next only when it can't do
the job.

| Route | What it uses | AI? | Typical time |
|---|---|---|---|
| 1. rules | fixed phrases → `open`, AppleScript, `pmset` | no | milliseconds |
| 2. recipes | replays a run you confirmed worked | no | about a second |
| 3. planner | shell, AppleScript, Shortcuts, deep links, menu bar, accessibility tree; at most 3 single looks at the screen | yes, screenshots only when stuck | 5–30 s |
| 4. screen | screenshots plus mouse and keyboard (OpenAI or Claude computer use) | yes | 30 s or more |

Inside the planner, accessibility comes first. In browsers and Electron apps `get_ui` lists the
page, not the browser around it, and its first line is the focused element
(`focus: [1] textarea 'Message Body'`), so after pressing Reply or Compose the planner types
straight into the box. When accessibility really can't see a target (a canvas, an odd custom
widget), the planner uses `look`: one screenshot of the front window, sent to the same model as an
image. Then it uses `click_at` on a point of that image and goes back to accessibility. A task
gets at most 3 looks, and they count as screenshots in the receipt. Handing the whole task to the
screen route (`use_screen`) is the last resort: after 3 looks, or for tasks that are visual by
nature (drawing, games).

### Screenshots only when needed

Saarthi doesn't record your screen, and it doesn't take a screenshot at every step. It reads apps
through macOS accessibility (button names, field labels, the text in the window) and runs commands
directly. It takes a screenshot only when that can't see what it needs, such as a canvas or an odd
custom widget: at most 3 single looks per task, then the screen route as a last resort. (If you pick
the Screen control mode, it uses screenshots throughout, by your choice.) The receipt for each task
shows how many screenshots it took.

**Why accessibility is cheaper than screenshots.** A list of a window's controls is text, often
smaller than an image of the same window, but the bigger saving is fewer model calls. Each control
has an exact id, so the planner can do several actions in one reply (fill, press, done) and doesn't
misclick. Driving by screenshots needs a fresh image and a model call for nearly every click. From
our own run logs (29 planner tasks, 4 screen-route tasks; median per task):

| | Accessibility + commands (planner) | Screenshots (screen route) |
|---|---|---|
| Model calls | 4 | 26.5 |
| Input tokens per call | about 4,300 | about 7,200 |
| Input tokens per task | about 18,500 | about 190,000 |
| Time | 20 s | 159 s |

So a task done through accessibility used about a tenth of the tokens and an eighth of the time. The
screen-route sample is small and those were harder, visual tasks, so treat it as a rough guide.

## Run from source (command line)

The engine is a Python package with a `saarthi` command. Requires macOS and Python 3.10+.

```bash
git clone https://github.com/dikshantrajput/Saarthi.git && cd Saarthi
python3 -m venv .venv
source .venv/bin/activate
pip install -e .            # extras: [remote] QR code for pairing, [claude] Claude screen route, [dev] ruff
cp .env.example .env        # then add your OPENAI_API_KEY
```

Open a new terminal later? Run `source .venv/bin/activate` in the project folder first, or call
`.venv/bin/saarthi` directly. All settings are in [Configuration](#configuration).

Give the app you run it from (Terminal, iTerm, VS Code) these permissions in
**System Settings → Privacy & Security**, then restart that app:

- **Accessibility**: to read UI elements and send clicks and keys. Without it, input is silently ignored.
- **Screen Recording**: only needed for the screen route.

## Using Saarthi

From the command line:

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

**Fewer questions:** add `--trust` to `--auto` (in the Mac app: Settings → General → **Allow risky
commands too**) and risky-looking shell commands and scripts (`mv`, `curl`, `kill`, `git push`, writing
into a file, ...) run without asking. They're still shown in the step list. Sending, deleting (`rm`,
Trash), buying or paying, `sudo` and shutting down still ask, and so do buttons named like Send,
Delete or Buy. Off by default. Phone tasks always ask.

Run `saarthi --help` for every option.

### Modes

How a task is done, set in the Mac app (Settings → General → How Saarthi works), per phone, or with `--mode`:
- **Fast** (default): works in the background, then shows the result where the work was done (the new event
  opens in Calendar.app: "Added — 12:00 today."). Some apps ask once for permission to be controlled.
  When it presses a button in the app you have in front, the pointer glides onto it first, so you
  can see what it's doing. That's just the mouse: no extra model calls or tokens
  (`SAARTHI_POINTER=0` turns it off).
- **Show me**: brings each app to the front and does everything through its visible buttons and
  fields, with the pointer on each one first. Slower, and it costs more: it avoids background
  scripts, so tasks take more steps.
- **Screen control**: screenshots and the real mouse. No app permissions, works in any app, slower and
  costs more. Recommended on the phone: every step shows up there with the click marked.

Say "use the screen", "show me how" or "do it quickly" in a task to override the mode for that task.
"Show it to me" opens the last result in the same app. A plain "add it to my calendar" asks once whether
you mean Apple or Google Calendar and remembers the answer. Details: [docs/mac-app.md](docs/mac-app.md#how-saarthi-works-fast-show-me-screen-control).

### Menu-bar app

Most people should [download the app](#get-started). To build it yourself, `scripts/build_app.sh` builds **Saarthi** (`dist/Saarthi.app` and `dist/Saarthi.dmg`), a menu-bar app on this engine with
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
- **A task** you say runs as soon as it's transcribed. If it was misheard, say "stop" or press Stop;
  anything risky still waits for your click.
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
- **No filler while it waits:** no "Still on it" or "This one's taking a bit". A slow step stays
  quiet; the step list shows it's working.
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

saarthi reads a `.env` file from the current folder or a parent folder (start from `.env.example`).
Variables already set in your shell override it, and command-line flags override both. `.env` is
git-ignored, so your key stays out of the repo. The Mac app keeps its settings and key in the app instead.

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

## Contributing

Bug reports, fixes and new rules or tools are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md), and please
follow the [Code of Conduct](CODE_OF_CONDUCT.md). Found a security problem? Report it privately, as
described in [SECURITY.md](SECURITY.md). Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) © 2026 Dikshant Rajput. Saarthi uses open-source packages under their own licences:
see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Saarthi isn't affiliated with Apple, OpenAI,
Anthropic or Tailscale.
