# macpilot

A macOS agent that does what you ask in plain words, using the cheapest reliable route first.
Screenshots and mouse clicks are the last resort, not the default.

| Route | What it uses | AI? | Typical time |
|---|---|---|---|
| 1. rules | fixed phrases → `open`, AppleScript, `pmset` | no | milliseconds |
| 2. recipes | replays a run you confirmed worked | no | about a second |
| 3. planner | shell, AppleScript, Shortcuts, deep links, menu bar, accessibility tree | yes, no screenshots | 5–15 s |
| 4. screen | screenshots plus mouse and keyboard (OpenAI or Claude computer use) | yes | 30 s or more |

Each route hands over to the next only when it can't do the job.

## Install

Requires macOS and Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .            # extras: [remote] QR code for pairing, [claude] Claude screen route, [dev] ruff
```

Open a new terminal later? Run `source .venv/bin/activate` in the project folder first, or call
`.venv/bin/macpilot` directly.

Then put your settings in a `.env` file in the project folder (see [Configuration](#configuration)).

Give the app you run it from (Terminal, iTerm, VS Code) these permissions in
**System Settings → Privacy & Security**, then restart that app:

- **Accessibility**: to read UI elements and send clicks and keys. Without it, input is silently ignored.
- **Screen Recording**: only needed for the screen route.

## Use

```bash
macpilot "open safari"                                   # rule, no AI
macpilot "volume 30"
macpilot --auto "make a note called Groceries with milk and eggs"
macpilot --dry-run "turn on do not disturb"              # shows the plan, changes nothing
macpilot --screen-only "draw a cat in excalidraw"        # straight to screenshots
macpilot --screen claude "..."                           # Claude computer use for the screen route
macpilot-report                                          # pass rate, time and cost per route and model
```

Without `--auto`, every action that changes something asks first. Some actions ask even with
`--auto`, and need an explicit `y`:
- destructive-looking commands (`rm`, `sudo`, `send`, `delete`, ...)
- buttons and menus named like Delete, Send, Buy, Sign Out
- delete key combos

Run `macpilot --help` for every option.

### Menu-bar app

`scripts/build_app.sh` builds **Saarthi** (`dist/Saarthi.app` and `dist/Saarthi.dmg`), a menu-bar app on this engine with
- a hotkey (⌥Space)
- a live log
- approval cards
- a Stop button

It bundles its own Python, so it needs no setup beyond the macOS permissions. Building, signing,
and opening an unsigned download are covered in [docs/mac-app.md](docs/mac-app.md).

### Remote control from your phone

`macpilot serve --tailscale` gives your phone a control page, from anywhere, over your private Tailscale network:
- type or speak a task
- watch the screen
- approve risky steps
- press **STOP**

To try it at home first, `macpilot serve --lan` works on the same Wi-Fi with no setup.

**Full guide:** [docs/remote.md](docs/remote.md). It covers Tailscale setup, pairing, an end-to-end
test checklist, security, and troubleshooting.

### Configuration

macpilot reads a `.env` file from the current folder or a parent folder. Variables already set in
your shell override it, and command-line flags override both. `.env` is git-ignored. Commit a copy
with the values blanked as `.env.example`.

```bash
# .env
OPENAI_API_KEY=sk-...                # required for the planner and the OpenAI screen route
OPENAI_MODEL=gpt-6.1-terra           # default
MACPILOT_EFFORT=low                  # planner reasoning effort: low | medium | high
MACPILOT_SCREEN=openai               # screen route backend: openai | claude
ANTHROPIC_API_KEY=                   # only for MACPILOT_SCREEN=claude (or run `ant auth login`)
MACPILOT_CLAUDE_MODEL=claude-opus-5-5
MACPILOT_RUNS=runs                   # where logs, results.jsonl and recipes.json go
MACPILOT_OVERLAY=1                   # 0 turns off the on-screen trail and highlights
MACPILOT_PORT=8765                   # macpilot serve: local port
MACPILOT_NTFY_URL=                   # macpilot serve: optional push alerts, https://ntfy.sh/<random-topic>
MACPILOT_CONFIG_DIR=~/.config/macpilot   # where paired-phone sessions are kept
MACPILOT_API_TIMEOUT=90              # seconds per model call before retrying
MACPILOT_REVIEW=0                    # 1 = ask "did it work?" after each task
```

### Recipes

When the planner finishes a task, the steps it ran are saved to `runs/recipes.json`. The next time
you ask the same task, word for word, they replay with no model call:
- **Safety:** each step goes through the same confirmation gate.
- **Elements:** buttons and fields are found again by their label, since element ids change every run.
- **Failures:** a recipe that fails is deleted, and the planner makes a fresh one.

To delete one yourself: `macpilot --forget "the task"`. To be asked "did it work?" after each task,
and save recipes only for runs you confirm, use `--review` or `MACPILOT_REVIEW=1`.

### Logs

Each run writes `runs/<timestamp>/`:
- `actions.jsonl` with every action, its result and timing
- `summary.json`
- for the screen route, `step_NNN.png` screenshots marked with where it clicked

`runs/results.jsonl` keeps one line per run. Set `--runs-dir` or `MACPILOT_RUNS` to store them elsewhere.

### Visual overlay

The agent shows its moves on screen:
- mouse movement with a trail
- click ripples
- highlight boxes
- a status pill

These draw in a click-through window that screenshots don't capture. Disable it with `MACPILOT_OVERLAY=0`.

### When something goes wrong

Errors end with one sentence saying what to do, not a stack trace:
- API key problems, unknown models, missing credits and network failures
- missing permissions
- a locked screen

Network hiccups, rate limits and server errors are retried 3 times first.
[docs/troubleshooting.md](docs/troubleshooting.md) lists every message, what causes it, and how
each kind of failure is handled.

## How the planner stays fast

- The current window's element list goes with the task, so the model can act right away.
- It sends all its actions plus `done` in one reply. They run in order and stop at the first failure.
- An element list is sent again only after something changed, and only if it differs from the last one.
- It runs at low reasoning effort by default (`--effort` to change), since most planner steps are
  simple tool choices.

## Project layout

```
macpilot/
  cli.py            entry point (`macpilot`, `macpilot serve`, `macpilot bridge`)
  bridge.py         `macpilot bridge`: JSON-lines engine for the menu-bar app (BridgeIO)
  pipeline.py       the route chain: rules -> recipes -> planner -> screen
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
  keyboard.py       key names, typing, Accessibility permission check
  screen.py         capture and coordinate mapping
  console.py        terminal I/O (swap it out for a remote front end)
  runlog.py         run logs and results.jsonl
  report.py         macpilot-report
  overlay.py        on-screen drawing (separate AppKit process)
  overlay_client.py talks to the overlay
  remote/
    server.py       `macpilot serve`: HTTP API, pairing, event stream, live view
    session.py      phone-side approvals, Stop, one-task-at-a-time runner
    auth.py         one-time pairing codes and hashed sessions
    system.py       keep-awake, Tailscale, ntfy alerts, screenshots
    static/         the phone page (plain HTML/CSS/JS, no build step)
macapp/             the menu-bar app (SwiftUI, Swift package; built by scripts/build_app.sh)
scripts/            build_app.sh: .app + .dmg with bundled Python, signing
docs/               mac-app.md (menu-bar app), remote.md (phone control), troubleshooting.md (every error)
tests/              unit tests; no API calls, nothing touches the Mac (remote tests use a local server)
```

## Development

```bash
pip install -e ".[dev]"
python -m unittest discover -s tests -v
ruff check macpilot tests
```
