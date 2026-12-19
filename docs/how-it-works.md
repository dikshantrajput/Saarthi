# How Saarthi works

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

## Screenshots only when needed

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

The landing page is in [site/](../site/): static HTML, CSS and JS, no build step. Preview it with
`cd site && python3 -m http.server 4173`, then open http://127.0.0.1:4173. Deploying, the domain and the
download link are in [site/README.md](../site/README.md); the videos to record are in
[site/VIDEOS.md](../site/VIDEOS.md).
