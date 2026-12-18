# Saarthi: the menu-bar app

Saarthi is a menu-bar app around the same engine the `saarthi "task"` command uses. It has:
- a task box with a shortcut (default **⌥Space**): tap it to open, hold it to talk
- a result card with the answer, and the steps taken in plain words
- approval cards
- a big **Stop** button

It bundles its own Python, so the Mac it runs on needs no Python, Homebrew or venv. It runs on
Apple Silicon and macOS 13 or later.

- [Build it](#build-it)
- [Keep permissions across rebuilds: the saarthi-dev certificate](#keep-permissions-across-rebuilds-the-saarthi-dev-certificate)
- [For testers: opening an unsigned download](#for-testers-opening-an-unsigned-download)
- [First run](#first-run)
- [Using it](#using-it)
- [Voice](#voice)
- [How it works](#how-it-works)
- [Later: Developer ID and notarization](#later-developer-id-and-notarization)
- [Troubleshooting](#troubleshooting)

## Build it

You need Xcode or the Command Line Tools (`xcode-select --install`), plus internet access the first
time, for the CPython download and PyPI.

```bash
scripts/build_app.sh            # makes dist/Saarthi.app and dist/Saarthi.dmg
open dist/Saarthi.app
```

The script:
1. Builds the Swift app with SwiftPM (the package is in `macapp/`).
2. Downloads a pinned, checksum-verified CPython from
   [python-build-standalone](https://github.com/astral-sh/python-build-standalone).
3. Installs the Saarthi engine and its dependencies into the bundled CPython, then trims and precompiles it.
4. Writes `Info.plist` and signs everything.
5. Checks that the signed engine starts, then makes the DMG.

| Option | What it does |
|---|---|
| *(none)* | Signs with the `saarthi-dev` certificate if you have one, otherwise ad hoc |
| `--adhoc` | Ad-hoc signing even if `saarthi-dev` exists |
| `--identity NAME` | Signs with another keychain identity |
| `--skip-dmg` | Builds only the .app |
| `--developer-id ID --notarize PROFILE` | For later: see [below](#later-developer-id-and-notarization) |

**Ad hoc vs `saarthi-dev`:** macOS remembers Accessibility and Screen Recording per code signature.
An ad-hoc signature changes with every build, so every rebuild means granting both again. A
self-signed certificate keeps the signature's identity the same, so permissions survive rebuilds.

To run the app from source while you work on the Swift side, skip the bundled Python:

```bash
swift build --package-path macapp
SAARTHI_DEV_PYTHON=$PWD/.venv/bin/python macapp/.build/debug/Saarthi
```

When started this way from a terminal, macOS credits the terminal's permissions, not the app's.

## Keep permissions across rebuilds

macOS remembers Accessibility, Screen Recording, Automation and Calendar permission against the
app's *designated requirement*. An ad-hoc build's requirement is its exact code hash, so every
rebuild looks like a new app and asks again. `scripts/build_app.sh` signs with a real identity
instead ([scripts/signing.sh](../scripts/signing.sh) picks it):

1. the Apple Development certificate with SHA-1 `9628493BE2C2AA63333D97EFD885E9A7D2D00842`
   (set `SAARTHI_SIGN_SHA1` to use another one);
2. else the first valid code-signing identity whose name has no email address in it (Xcode's
   personal-team certificates carry one and change when they renew), such as `saarthi-dev` below;
3. else ad hoc, with a loud warning that permissions will reset.

The app and the bundled Python are signed with a requirement that survives rebuilds:

```
identifier "dev.saarthi.app" and anchor apple generic and certificate leaf[subject.OU] = "<team>"
```

(the Python with `dev.saarthi.python`). The build prints the identity and requirement at the end.
Check it:

```bash
codesign -dv --verbose=2 dist/Saarthi.app 2>&1 | grep -E 'Identifier|Authority|TeamIdentifier|Signature'
codesign -d -r- dist/Saarthi.app
```

`Signature=adhoc` or `cdhash H"..."` in the requirement means it fell back to ad hoc. To clean up
grants made to old ad-hoc builds, see [troubleshooting](troubleshooting.md#permissions-asked-again-after-every-rebuild).

### No Apple Development certificate: make saarthi-dev

Do this once on the Mac where you build.

1. Open **Keychain Access**. From the menu, choose **Keychain Access → Certificate Assistant → Create a Certificate…**
2. Fill in:
   - **Name:** `saarthi-dev` (exactly this)
   - **Identity Type:** Self Signed Root
   - **Certificate Type:** Code Signing
3. Click **Create**, then **Done**. It's saved in your **login** keychain.
4. **Trust it for code signing.** Without this step, `codesign` says "no identity found":
   - Find `saarthi-dev` under login → My Certificates and double-click it.
   - Open **Trust**.
   - Set **Code Signing** to **Always Trust**.
   - Close the window and enter your password.
5. Check:
   ```bash
   security find-identity -v -p codesigning | grep saarthi-dev    # should print one line
   ```
6. Run `scripts/build_app.sh`. Without the Apple Development certificate it now signs with `saarthi-dev`.

The first time `codesign` uses the key, macOS asks for your login password. Click **Always Allow**.

If you previously granted permissions to an ad-hoc build, remove that Saarthi entry (select it,
click **−**) in both Accessibility and Screen Recording, then grant them again once.

This certificate only helps on your Mac. On other Macs the app still counts as unsigned (next section).

## For testers: opening an unsigned download

The app isn't signed by an Apple Developer ID yet, so macOS blocks it the first time.

1. Open `Saarthi.dmg` and drag **Saarthi** to **Applications**.
2. Open Saarthi from Applications. macOS says it "cannot be opened" or "can't be checked for
   malicious software". Click **Done** (or **OK**), not Move to Trash.
3. Open **System Settings → Privacy & Security**. Scroll to the Security section and click **Open Anyway**
   next to the Saarthi message. Enter your password, then click **Open Anyway** again.

Or do it in Terminal instead of steps 2–3:

```bash
xattr -dr com.apple.quarantine /Applications/Saarthi.app
```

Only do this for a copy downloaded from the official [Releases](https://github.com/dikshantrajput/Saarthi/releases) page, or one you built yourself.

## First run

A **Set up Saarthi** window opens. Each line turns green as soon as the permission is on, with
no restart:

| Permission | Needed for | Button |
|---|---|---|
| Accessibility | every task: reading buttons, clicks, typing | opens Privacy & Security → Accessibility. Turn on **Saarthi**. |
| Screen Recording | only the screenshot route | opens Privacy & Security → Screen & System Audio Recording. Turn on **Saarthi**. If macOS offers **Quit & Reopen**, click it. |
| Microphone | optional: talking to Saarthi | asks once (Allow). If you said no, it opens Privacy & Security → Microphone. |
| Speech Recognition | only with Apple's recognizer (Settings → Voice) | asks once; shown only when that's chosen |
| Calendar | adding, moving and finding events without driving Calendar.app | asks once (Allow Full Access). |
| OpenAI API key | anything beyond fixed phrases like "volume 30" | opens Settings. The key is stored in your Keychain. |

Each line says in one sentence why it's needed.

**What the engine sees** shows the same two checks made from inside the engine process. They should
match the app's. If they don't, see [Troubleshooting](#troubleshooting).

**Control your apps.** macOS asks separately for every app Saarthi scripts (Calendar, Notes, Mail,
Reminders, Music, Finder, System Events, browsers), and there is no way to approve them all at once
(only an MDM profile can). So setup has one button, **Allow Saarthi to control your apps**. It asks
each installed app in turn, skips the ones already allowed, and shows a checklist (allowed / turned off /
not asked yet). Click **OK** on each prompt. The same checklist is in **Settings → General → App
permissions**, with **Open System Settings** for any you turned off.

Most tasks don't need these at all: Saarthi prefers routes that need no Automation (EventKit for
Calendar, `open`, Accessibility clicks), and keeps AppleScript as a last resort. If an app is turned off
mid-task, the result says which one and offers the System Settings pane, and the task tries another
route instead of failing.

## How Saarthi works: Fast, Show me, Screen control

**Settings → General → How Saarthi works** (also the chip at the top of the popover):

| Mode | What it does | Why pick it |
|---|---|---|
| **Fast** (default) | Works in the background (EventKit, AppleScript, Accessibility), then opens the result where it did the work: the event in Calendar.app, the note in Notes. In the app you have in front, the pointer glides onto each button before it presses it (no extra tokens; `SAARTHI_POINTER=0` turns it off). | Fastest and cheapest. Some apps ask once for permission. |
| **Show me** | Brings each app to the front and does every step through its visible buttons and fields, the pointer on each one first. | To follow along or learn the steps. Slower and costs more: more steps, no background scripts. |
| **Screen control** | Every step through screenshots and the real mouse. | No app permissions, works in any app; slower (about 5–10 s a step) and costs more. |

- A phrase in the task overrides the setting for that task: "use the screen", "show me how", "do it
  quickly". Fixed rules ("volume 30") stay instant in every mode.
- Screen control needs Accessibility and Screen Recording. If one is missing it says which and offers
  the pane; it never quietly falls back to another mode.
- While a task waits for an app-permission prompt in Fast, the popover offers **Use Screen control**.
- The result's receipt starts with the mode: "Screen control · 6 steps · 48 s". `summary.json` records it.
- **Dry run** is separate and works in every mode. CLI: `saarthi --mode fast|show|screen` (or
  `SAARTHI_MODE`). `--screen-only` is Screen control that also skips the fixed rules.
- Tasks from the phone use the phone's own mode ([remote.md](remote.md#modes)); they don't change the Mac's.

## Using it

- **Open:** press **⌥Space**, or click the pony's head in the menu bar. Right-click it for a menu.
  A dot on the head shows its state: blue while working, orange when it's waiting for your answer,
  red after an error.
- **Run a task:** type it and press Return. The popover closes so the agent works on the app that
  was in front. A small strip at the top right shows progress and has a **Stop** button. That strip
  never takes keyboard focus, so it can't catch the agent's keystrokes.
- **Steps:** while a task runs, the popover (and the floating strip) shows its steps in plain words,
  "Opening your unread emails in Gmail", "Reading the first email", with a spinner on the current one and
  ✓ or ✗ when it ends. "Thinking…" means a model call is deciding the next step. The exact tool calls,
  `[ai N]` timings and engine messages are under **Details**.
- **When a task ends**, the result comes to you:
  - **A reply or an answer** ("hey", "read my first 3 unread emails and tell me") opens the popover on
    the result card, if it came within 20 seconds. Later than that you've probably moved on, so it
    waits in the strip instead of jumping in front of what you're typing.
  - **A task that did something** ("make a note called Groceries"): the floating strip shows the result
    for a few seconds ("✓ Made a note called Groceries", 15 s for an error), with **Show** and ✕. It
    never takes keyboard focus.
- **Result card:** in the popover, above the steps, and it stays until the next task:
  - **A question** ("read my first 3 unread emails and tell me") shows the answer itself, as a short
    list. A long answer makes the popover taller, up to a limit, then scrolls. The window button opens
    it in a window of its own.
  - **Copy** puts the answer (or the summary) on the clipboard. **Speak** reads all of it aloud, even
    when spoken replies are muted.
  - **An error** says what went wrong in plain words, with one thing to try.
  - A receipt at the bottom: the route (rules, saved recipe, planner, screen), the time, model calls,
    and "no screenshots" when none were taken.
- **Notification:** after a task that took over 10 seconds, if the popover is closed or another app
  is in front, a macOS notification shows the result (and
  the first line of the answer), so it waits in Notification Center if you'd switched away. Click it to open the popover on the result card. macOS asks once
  whether Saarthi may notify; System Settings → Notifications → Saarthi changes it. Not shown for a
  task you stopped. Needs the built app (`swift build` binaries can't post notifications).
- **The pony** follows the task: thinking between steps, running while a step runs, pause sign while it
  waits for your answer, a check mark when done, a warning sign after a failure.
- **Approvals:** when a step needs your OK, the popover opens with a card at the top, above everything
  else:
  - **Allow** runs the step.
  - **Reject** with a reason tells the AI why, and it tries another way.
  - **Reject** with no reason stops the task.

  Risky steps (`rm`, `sudo`, send, delete, buy…) are marked **⚠**. They always ask, even with
  auto-approve on, and need a click: Return doesn't count. These are the same rules as in the terminal.

  Settings → General → Tasks also sets the **step limits**: model calls per task for the planner
  (40) and for the screen route (60, a screenshot each, so they cost far more). A task that hits
  one stops and says where to raise it. The screen route starts a fresh context every 10 steps
  (`SAARTHI_SCREEN_WINDOW`), so earlier screenshots aren't paid for again on every call.

  Settings → General → **Allow risky commands too** (needs auto-approve, off by default) lets other
  risky-looking shell commands and scripts (`mv`, `curl`, `kill`, `git push`, writing into a file…)
  run without asking; they still show in the step list. Sending, deleting, buying, `sudo`,
  shutting down, and buttons named like Send, Delete or Buy still ask. Tasks from the phone always ask.
- **Stop:** takes effect before the next step. A model call already in flight finishes first. If
  that takes more than 8 seconds, **Force stop** restarts the engine.
- **Settings:**
  - **General:**
    - API key (Keychain)
    - model (default `gpt-6.1-terra`) and effort
    - auto-approve
    - review mode
    - recording mode
    - open at login
  - **Shortcut:** change the hotkey.
  - **Voice:** hold to talk, speech to text (OpenAI or Apple), names to keep exact, spoken replies.
  - **Phone:** the phone remote.
  - **Engine:** restart the engine, open its log, open the runs folder.
- **Recording mode:** leaves the on-screen trail and highlights visible to screen recordings. It's off
  by default, because when it's on, the model's screenshots can show them too.
- **Phone remote:** runs the same server as `saarthi serve` inside the app. Phone and desktop
  share one task queue, and approvals can be answered from either. Pairing shows a QR code. Setup
  and security are in [remote.md](remote.md). Approvals time out after 2 minutes while it's on, and
  after 15 minutes otherwise.

## Voice

- **Talk:** hold **⌥Space** (or the 🎤 button next to the task box) and speak; let go to send. A quick
  tap still opens and closes the popover. Listening starts 0.3 s after you press, so press, then speak.
  The mic is only open while you hold it.
- **Tasks:** what you said runs as soon as it's transcribed (with Apple's recognizer, the words appear in
  the task box as you speak). Misheard? Say **"stop"** or press **Stop**; risky steps still wait for a click.
  If a task is already running, what you said waits in the task box for you to press **Run**.
- **During a task:** the popover stays shut, so the agent keeps working on the app in front. Hold the
  shortcut and say **"stop"** ("ruko", "bas") to stop it, or **"yes" / "no"** ("haan", "nahi") to answer
  a safe approval. The floating strip shows that it's listening.
- **The voice rule:** a spoken answer is accepted for **safe** approvals only. A risky step (marked ⚠:
  delete, send, `rm`, …) needs a click whatever you say. The engine refuses it too
  (`RemoteIO.try_answer`), so no front end can get around it by mistake.
- **Approval cards** lead with a plain question, "Send the email to Rahul with report.pdf attached?".
  The exact call is under **Exact step**. The planner writes that sentence for shell, AppleScript,
  click, menu and key steps (a short `intent` field, about 10 tokens). Other steps use templates.
- **While a task runs** (Settings → Voice → **Talk while working**):

  | | What it says |
  |---|---|
  | **Normal** (default) | "Sure." / "On it." / "Okay." for a spoken task (typed: a chime; nothing for a shortcut rule or a recipe, which ends in about a second); a milestone in goal terms at most every 10 s, none in the first 6 s ("Getting your inbox", "Found 3 unread"); findings as they're found ("First one's from Amagi, about a postal ballot") (no filler while a step is slow) |
  | **Chatty** | the same, with a milestone about every 6 s |
  | **Quiet** | approvals, errors and the result only |

  At the end it says only what's new: "That's all three; the full text is on screen". It says
  nothing while you talk (push to talk, or a live call), and nothing at all while another app is
  using the microphone (a Meet or Zoom call): the pill, the strip and the popover still show every
  line. Nothing it says names an app, browser, site, URL, menu or click you didn't name: steps
  ("Opening … in Google Chrome") are shown, never said, and so is a milestone that names an app.
  Milestones appear in the steps (💬), findings fill a **So far** card that becomes the
  answer. Esc, Stop or a new task drop whatever was waiting. A task asked on the phone is spoken on
  the phone; one asked here, here. The setting is shared with the phone page. Focus mode isn't
  checked: macOS only tells apps about Focus with an entitlement a self-signed build can't have.
- **Spoken replies** (Settings → Voice → Speak):
  - **When it matters** (default):
    - approval questions and errors that stop a task, always
    - the answer when the task asked for something: up to 3 items, then "the rest is on screen"
    - a reply ("Hey! How can I help?") in full
    - for something you can see (a search, the volume, dark mode), the screen is the answer: typed,
      a chime and the result in the strip; asked by voice, or after a task over 10 seconds, a few
      words about what you wanted ("Here's Magnus Carlsen.", "Turned it all the way up.")
  - **After every task**: the result of every task too.
  - **Never**.

  One rule decides this, in the engine: each line carries `important`; the app only applies this
  setting on top (not important: the chime, unless *After every task*). The result itself comes
  from the same narrator. Never the log or the steps, and nothing for a task
  you stopped. **Speaking voice** (Settings → Voice): *OpenAI* (default) says replies in the voice
  picked under Live, with `gpt-4o-mini-tts`: about $0.015 a minute of speech, so a short line costs
  a fraction of a cent (logged in `runs/voice_usage.jsonl` as `tts`: seconds and cost, never the
  words). The engine makes the audio, so the key stays there; it takes about a second, and without a
  key or the internet the Mac's voice says it instead. *This Mac* is free and offline. Speech stops when a new task
  starts, when you press Stop, and when you start talking. The 🔈 button at the top of the popover
  mutes it. It uses the Indian English voice (Rishi) and
  Hindi (Lekha) for Devanagari text. Better voices: System Settings → Accessibility → Spoken Content
  → System voice → Manage Voices → English (India).

**Speech to text** (Settings → Voice):

| Option | Languages | Cost | Privacy |
|---|---|---|---|
| OpenAI `gpt-transcribe` (default) | English, Hindi and Hinglish together (`languages: ["en","hi"]`). Hinglish comes out in Roman letters. | $0.0045 per minute of audio (≈ $0.27/hour; a 3 s command ≈ $0.0002) | Audio goes to OpenAI |
| Apple, on this Mac | one at a time: English (India) or Hindi (India). Hindi needs its Dictation language installed (System Settings → Keyboard → Dictation) | free | Stays on the Mac |

**Names to keep exact** (Settings → Voice): people, files and apps, comma-separated, e.g.
`Rahul, report.pdf, Mummy`. They're sent as OpenAI `keywords` (or Apple's contextual strings), along
with the names of the apps that are open. Saving restarts the engine between tasks.

Cost so far: `runs/voice_usage.jsonl` keeps one line per recording, with seconds, model and
estimated cost. What you said isn't stored there. To check transcription on real audio:
`python scripts/voice_check.py` (about $0.002; `--list` calls nothing).

Files:

| What | Where |
|---|---|
| Runs, recipes, results.jsonl, remote audit | `~/Library/Application Support/Saarthi/runs/` |
| Engine log (stderr) | `~/Library/Logs/Saarthi/engine.log` |
| Settings | `defaults read dev.saarthi.app` |
| API key | Keychain item "Saarthi OpenAI API key" (service `dev.saarthi.app`) |

The app doesn't read `.env` files. Recipes saved by the terminal version (`runs/recipes.json` in the
project) aren't shared with the app.

### Follow-ups

Settings → Voice → **Follow-ups**: *On* (default), *Offers only* (no facts), *Off*. Shared with the
phone page.

- Now and then, after a task, one short line: the obvious next step as an offer ("Want me to open
  his latest game?", "Should I reply to the second one?") or one fact that matters ("He's been world
  number one since 2011."). It comes from the planner's `done` reply (`followup`, at most 15 words,
  and `followup_task`, what a yes runs), so it costs no extra model call.
- Never after shortcut rules, recipes or routine tasks, never twice for one task, and not when you
  asked for something else while the task ran. After "help me with a few things like…" and one
  thing done: "What's next?".
- It's said after the result with a short pause (same importance as the result), and shown under
  the result card. **Yes, do it** runs the offer.
- After an offer to a task you asked by voice, the mic stays open for about 5 s: say "yes" or "sure"
  (or the next task). If you don't speak, nothing is sent, so it costs nothing. The offered task
  shows in the task box for 3 s like any spoken task, then runs with the usual approvals; a risky
  step still needs a click. "No" drops the offer.

## Conversation and memory

**The conversation** is the last few tasks, kept by the engine for follow-ups. One conversation for
everything: typed in the popover, push to talk, live voice and the phone.
- **In the popover** the earlier tasks show above the result, small, newest at the bottom (📱 marks one
  from the phone). A follow-up shows what it was taken to mean under your words: “can you do it for me?”
  → exit full screen. While it runs, the same line sits under the task box.
- **What counts as a follow-up:** a cheap pattern check, no AI: "do it", "that", "them", "the second
  one", "his/her/their", "again", "a little more/less", "undo", "yes/sure", "reply to it". A command that
  stands on its own ("volume 30", "do the dishes list in Notes") goes to the fixed phrases first, as before.
  - "again", "a little more/less" and "undo" after a fixed phrase (volume, brightness, dark mode, media)
    run at once with no AI: "volume to 40" → "a little more" → 50 → "again" → 60 → "undo" → 50.
  - "yes" accepts the last offer, even after the 30 s window for a spoken yes.
  - Everything else goes to the planner with a short "Conversation so far" note before the task. If it's
    still unclear, the result is one question with the likely meaning ("Exit full screen in Chrome?")
    and a **Yes, do it** button. A follow-up is never saved as a recipe.
- **What a turn keeps:** your words, what they meant, the route and outcome, the result, the answer
  (first 600 characters), a follow-up offer, a few things the task touched (the app, a URL, the label of a
  button it pressed) and the last fixed phrase's action. Approvals are unchanged: "delete them" asks.
- **How long:** 6 tasks; 30 minutes without a task ends it. **New conversation** (popover, Settings →
  Memory, phone) or saying "new conversation", "forget that" or "start over" clears it on every device.
  It is never written to disk.
- **Cost:** the note is about 100 tokens after one task and 200–400 after a few (at most about 1,500),
  sent with each planner call while a conversation is going. No extra model calls.

**Remembered facts** (Settings → Memory): only what you ask for. Say "remember that Rahul is
rahul@example.com" or "remember I use the Primary inbox", or add one in Settings; edit or forget them
there, or say "forget that Rahul…". "What do you remember?" lists them. Passwords, codes and card numbers
are refused. They live in `~/.config/saarthi/memory.json` (mode 600, this Mac only) and go to the planner
with every task while there are fewer than 30, then only the ones that share a word with the task.

Bridge commands: `{"cmd": "conversation", "clear": true}` and `{"cmd": "memory", "op": ...}`; events
`conversation`, `resolved` and `memory` (see the top of `saarthi/bridge.py`).

## Live voice

A conversation with Saarthi: talk, interrupt it, ask follow-ups, while the engine does the work.

**Start and stop**
- Click **〰 Live** at the top of the popover, or press **⌥⇧Space** from anywhere (change it in
  Settings → Live). Press it again, click **Hang up** in the pill, or just walk away: it hangs up after
  60 seconds with nobody talking and no task running, with a soft chime.
- Push to talk (hold ⌥Space) is unchanged. While a live call is on, holding it does nothing: just talk.

**While live**
- A small **floating pill** stays on screen in every app and Space. It shows the mascot and the state
  (*listening*, *thinking*, *working on the task*, *speaking*, *waiting for your tap*), a live waveform, a
  mute button and a red hang-up button. Click it to open the popover. Like the overlay, it stays out of
  the screenshots sent to the model unless recording mode is on.
- The popover shows the **transcript** of both sides (so you can spot a misheard word), the minutes and
  estimated cost of this call and of today, and how fast the last reply came. The result card, the
  steps and the approval cards work as usual.
- Short sounds: a rising chime when the call starts, a falling one when it ends, three beeps when a
  step needs your click. They follow the system volume.

**How a conversation goes**
- *"Saarthi, find the GST invoice from last month and email it to Rahul."* It says "On it." within
  about a second, then, while the task runs, the narrator's milestones and findings in its own words
  ("Opening Gmail." … "First one's from Amagi, about a postal ballot."), then the result in one
  sentence, without repeating what it already said. It never says "done" before the engine does, and
  says plainly when something failed.
- **Follow-ups:** "read the second email again", "reply to that one saying I'll be there". The voice
  model writes the task out in full when it knows what you mean ("Reply to the email from Priya Shah,
  subject 'Dinner on Friday', saying: I'll be there."), and otherwise passes your words as said: the
  engine keeps the same conversation as the popover and the phone, and resolves it (see
  [Conversation and memory](#conversation-and-memory)). A call starts with that conversation in the voice
  model's instructions, so it knows what you did before the call; "new conversation" clears both.
- **Interrupting** ("no wait", "ruko") stops Saarthi's voice at once and never stops a task. Say
  **"stop"** or **"cancel"** to stop the task.
- **Talking while a task runs:** "how's it going?" gets one line. A new request gets "I'm still on the
  first one. Stop it, or do this next?". One task can wait its turn (shown under the steps as *Next*).
- **Answers:** up to three short items aloud, then "the rest is on screen".
- **Language:** it answers in the language you used (English, Hindi, Hinglish) and keeps names of
  people, files and apps exactly.

**The tap rule.** Approval questions are read aloud. A *safe* step can be answered by voice. A *risky*
one (send, delete, `rm`, …) can't: Saarthi says "this one needs a tap; it's on your screen", and the
engine refuses a spoken answer itself (`RemoteIO.try_answer`), whatever the voice model does.

**One call at a time.** Starting live on the phone ends the Mac's call (and the other way round), so
two voices never talk over each other.

**Settings → Live**

| Setting | Default | |
|---|---|---|
| Model | `gpt-realtime-2.1-mini` | `gpt-realtime-2.1` is better and costs about 3× as much |
| Voice | Marin | ten voices; **Preview** plays a few seconds (OpenAI text-to-speech, about $0.0005) |
| Daily limit | 30 minutes | Mac and phone together. At the limit Saarthi says goodbye and hangs up; push to talk still works |
| Shortcut | ⌥⇧Space | |

**Cost** (OpenAI pricing, Dec 2026; per 1M tokens, audio in / out): mini $10 / $20, full $32 / $64.
Audio is 600 tokens a minute when you talk and 1,200 a minute when Saarthi talks, and each reply re-reads
the conversation (mostly cached, at $0.30 per 1M). A typical minute of conversation comes to about
**2–4 cents** on mini and **7–12 cents** on the full model. Your words are also transcribed for the
screen with `gpt-transcribe` ($0.0045 a minute). The popover's figure is worked out from the token counts
OpenAI reports after every reply. `runs/live_usage.jsonl` keeps one line per call: minutes, model,
voice, cost. Never audio or words.

**Privacy.** The mic is open only during a call: the pill and macOS's orange mic indicator show it.
Audio goes from the Mac to OpenAI over an encrypted WebSocket, with the API key from your Keychain.
Nothing is recorded to disk; the transcript is kept in memory until the next call.

**When it can't start, or stops by itself**

| What happened | What you see and hear | What to do |
|---|---|---|
| No API key, or a wrong one | "Live voice needs an OpenAI API key" / "OpenAI refused the API key" | **Settings** button → General |
| Microphone permission off | "The microphone is off for Saarthi" | **Open Settings** → Privacy & Security → Microphone |
| The network drops mid-call | falling chime, "Lost the connection" in the Mac's voice | the banner offers push to talk (hold ⌥Space) |
| The live model isn't available | "The live voice model … isn't available" | pick the other model in Settings → Live, or push to talk |
| The daily limit is reached | Saarthi says goodbye, then hangs up | push to talk, or raise the limit in Settings → Live |
| The engine crashed | Saarthi says it has to hang up | **Restart engine** in the banner |
| Live moved to the phone | "Live moved to your phone." | nothing: it's live there now |

Under the hood: the app owns the microphone (`AVAudioEngine` with voice processing on, so Saarthi
doesn't hear itself through the speakers) and the Realtime WebSocket. The engine provides the
instructions and the four tools (`saarthi/live.py`), and the app maps each tool call to a bridge
command: `run_task` → `run` (via live), `stop_task` → `stop`, `answer_approval` → `answer` (via
voice), `status` → `status`. Engine events come back as `live_note` events, which go into the
conversation as system messages.

## How it works

```
Saarthi.app (Swift, menu bar)
  └─ Contents/Resources/python/bin/python3 -I -B -m saarthi bridge     (child process)
        JSON lines: commands on stdin, events on stdout; stderr → engine.log
        └─ saarthi/overlay.py                                         (grandchild, on-screen trail)
```

- `saarthi bridge` (`saarthi/bridge.py`) reuses the remote server's `EventBus` and `Runner`.
  `BridgeIO` is `RemoteIO` answered from the app instead of the phone, so the pipeline isn't forked.
  The protocol is documented at the top of `bridge.py`.
- **Permissions:** the engine is a child of the app, so macOS treats Saarthi.app as the
  "responsible" process for its clicks, keystrokes, screenshots and Apple Events. The grants go to
  Saarthi, not to Python or a terminal.
- **stdout carries only protocol lines.** Anything the engine or a library prints goes to stderr.
  If the app quits or crashes, stdin closes, and the engine stops its task and exits.
- **Signing:** the script signs every Mach-O file inside out, then the app. Hardened runtime is on.
  - The Python binary gets `python.entitlements`:
    - library validation off, because PyPI wheels aren't signed by us
    - unsigned executable memory, for ctypes and PyObjC callbacks
    - Apple Events
  - The app gets `app.entitlements` (Apple Events).
  - `codesign --deep` isn't used. It doesn't reach code under `Contents/Resources` and can't give
    the Python binary its own entitlements.

## Later: Developer ID and notarization

TODO, once there's a paid Apple Developer account:

1. In Xcode, go to Settings → Accounts → Manage Certificates and create a **Developer ID Application** certificate.
2. Save notary credentials once:
   `xcrun notarytool store-credentials saarthi-notary --apple-id you@example.com --team-id TEAMID`
   It asks for an app-specific password from appleid.apple.com.
3. Build:
   ```bash
   scripts/build_app.sh --developer-id "Developer ID Application: Your Name (TEAMID)" --notarize saarthi-notary
   ```
   This signs with a secure timestamp, submits the DMG to Apple, waits, and staples the ticket.

The switch is in the script but hasn't been tested, since there's no account yet. Expect to adjust
entitlements if notarization rejects something. `xcrun notarytool log <id>` says what.

## Troubleshooting

| Problem | Fix |
|---|---|
| Hotkey does nothing | Another app has ⌥Space (Spotlight alternatives, Raycast, Alfred). Choose another in Settings → Shortcut. |
| Permission toggles on but setup stays red | Rebuilt with ad hoc signing: remove the old Saarthi entry (**−**) and add it again. Or use the saarthi-dev certificate. |
| "What the engine sees" red, app green | Click **Check again**. The engine restarts by itself when a permission changes, but only between tasks. |
| Screen Recording still off after enabling | Quit Saarthi (right-click icon → Quit) and open it again. |
| Banner "The engine stopped unexpectedly" | Click **Restart engine**. The last error line is in the banner. The full log is Settings → Engine → Show engine log. |
| "No OpenAI API key" | Settings → General → paste the key → Save. Fixed phrases work without one. |
| macOS asks for your password for "dev.saarthi.app" Keychain item | The signature changed (ad hoc rebuild). Click **Always Allow**. |
| Holding ⌥Space does nothing | Settings → Voice → "Hold ⌥Space to talk" is on? Microphone allowed (Settings → Privacy & Security → Microphone → Saarthi)? |
| "Voice needs the built app" | A `swift build` binary has no Info.plist, and macOS kills apps that open the mic without one. Use `scripts/build_app.sh`. |
| "On-device recognition … isn't installed" | Add that language under System Settings → Keyboard → Dictation, or use OpenAI. |
| A spoken "yes" did nothing on a ⚠ card | That's the rule: risky steps need a click. |
| Build: "isn't trusted for code signing" | Step 4 of the [certificate section](#keep-permissions-across-rebuilds-the-saarthi-dev-certificate). |
| Build: "Operation not permitted" copying the app | The script stages the DMG under `$TMPDIR` for this reason. If you changed that, macOS 15's App Management protection blocks writing into a signed .app in your home folder. |
