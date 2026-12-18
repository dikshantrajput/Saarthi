# Errors and troubleshooting

saarthi is built to fail in a clear sentence that says what to do, not with a stack trace. This
page lists what can go wrong, what you'll see, and how it's handled.

## How errors are handled

| Where it fails | What happens |
|---|---|
| A **tool step** fails (a shell command exits non-zero, a button is gone, a menu item is disabled) | The error goes back to the model as the tool's result. The rest of that reply is skipped, and the model gets the fresh window contents and tries another way. |
| The model sends **invalid tool arguments** | The model is told, and corrects itself on the next turn. |
| An element **changed or disappeared** between listing and pressing | Refused before acting ("element [3] changed from 'Save' to 'Delete'"), so nothing wrong is clicked. |
| A **saved recipe** fails | The recipe is deleted and the planner handles the task fresh. |
| An **API call** fails (key, model, credits, network) | Connection errors, rate limits and server errors are retried 3 times with backoff. If it still fails, the task ends with a one-line explanation. It does **not** fall through to the screen route, which would hit the same error and cost more. |
| A model call **hangs** | Each call is limited to 90 s (`SAARTHI_API_TIMEOUT`), and then retried. |
| **Screen Recording** permission is missing | The screen route doesn't start. It would only see the wallpaper and click blindly. |
| **Accessibility** permission is missing | Saarthi exits with the steps to fix it. Without it, macOS silently ignores clicks and keys. |
| **Accessibility** permission is **stale** (listed as on, but macOS refuses every call, e.g. after an ad-hoc rebuild of the app) | The startup check really reads the front app's windows, not just `AXIsProcessTrusted`. A refused call (`kAXErrorAPIDisabled`, or `kAXErrorCannotComplete` from Finder too) ends the task with the re-add message below, in the Mac app and on the phone. It is never reported as "has no open window". |
| An element **went stale** while the page re-rendered (Gmail loading its inbox) | `press`/`fill` look it up again once by the same name and role. With exactly one match they act on it and say so; otherwise the model gets the error. |
| You **reject** an action | With a reason, the model gets the reason and tries another way. With no reason, the task stops. |
| **Ctrl+C**, phone **STOP**, or the mouse slammed into a **screen corner** | The task stops before its next action, and the run is saved as "aborted". |
| The **overlay** can't start | Ignored: the agent works without the trail and highlights. |

Every run ends with an **outcome** in `runs/results.jsonl` and `saarthi-report`:

| Outcome | Meaning |
|---|---|
| `finished` | The model said it was done (you still confirm with y/n/partial) |
| `escalate` | The planner handed over to the screen route (shown as `planner->screen`) |
| `max_steps` | Hit the step limit: 40 planner calls and 60 screen calls by default. Raise them in Settings → General → Tasks, or with `--max-steps` / `--screen-steps` (`SAARTHI_MAX_STEPS` / `SAARTHI_SCREEN_STEPS`) |
| `rejected` | You stopped it at an approval |
| `aborted` / `stopped` | Ctrl+C, the failsafe corner, or STOP on the phone |
| `error` | An API or permission problem; the message says what |
| `refusal` | The model declined the task (Claude screen route) |
| `dry-run` | Nothing was changed |

## Messages you might see

### Setup

| Message | Fix |
|---|---|
| `zsh: command not found: saarthi` | `source .venv/bin/activate` in the project folder, or run `.venv/bin/saarthi` |
| `Accessibility permission is missing ...` | System Settings → Privacy & Security → Accessibility: turn on your terminal app (or VS Code), then quit and reopen it |
| `Saarthi lost Accessibility permission (it is missing or stale ...)` (the Mac app) / `Accessibility permission is missing or stale for the app running saarthi` (terminal) | The entry in System Settings no longer matches this copy of the app. Open System Settings → Privacy & Security → Accessibility, remove Saarthi (or your terminal app) with the minus button, add it again, and reopen it. In the Mac app, Setup & permissions → **Reset** does the removal for you. |
| `Screen Recording permission is missing ...` | System Settings → Privacy & Security → Screen & System Audio Recording: same as above |
| Clicks do nothing, no error | Same Accessibility fix. If you run from VS Code, permissions can be lost when it runs from a temporary location; move VS Code to /Applications. |

### Model and API

| Message | Cause and fix |
|---|---|
| `No OpenAI API key found` | Put `OPENAI_API_KEY=...` in `.env` in the folder you run from |
| `OpenAI rejected the API key (401)` | The key is wrong or revoked; create a new one |
| `OpenAI doesn't know the model 'X' ... (404)` | The model name is wrong, or your key can't use it: set `OPENAI_MODEL` in `.env` or pass `--model` |
| `... can't use that (403)` | The key's project doesn't have access to that model |
| `... out of credits or over its spending limit` | Add credit, or raise the limit in OpenAI billing |
| `... rate limit hit, even after retries` | Wait a minute; lower `--max-per-hour` for phone use |
| `Can't reach OpenAI` | No internet on the Mac, or a VPN/proxy blocking it |
| `... didn't answer within 90s` | Slow or overloaded; try again, or set `SAARTHI_API_TIMEOUT=180` |
| `... server problem` | The provider is having issues; try again later |
| `The model 'X' can't do this request` | Usually the model doesn't support the computer-use tool: use another model for the screen route |
| `No Anthropic API key found` | Only for `--screen claude`: run `ant auth login` or set `ANTHROPIC_API_KEY` |

### During a task

| Message | Meaning |
|---|---|
| `[rules] failed: ... falling through to the AI` | For example, an app name that doesn't exist: the AI gets a try |
| `[recipe] failed at step N ... deleted the stale recipe` | The app's layout changed; the AI makes a new recipe |
| `element [N] is gone (UI changed)` / `changed from ... to ...` | Safety re-check before clicking; the model gets a fresh list |
| `⚠ destructive-looking shell command, confirm [y / n]` | A risky action: it always asks, even with `--auto` |
| `the screen is locked: ...` | Screenshots and clicks can't reach apps while locked; the screen route is skipped |
| `(Frontmost app is Terminal ... not shown)` | The agent never reads its own terminal; it opens the target app first |
| `No running app matching 'X'` | The model asked about an app that isn't open; it will open it |
| `X has no open window.` | The app really has zero windows (permission problems get their own message) |
| `X isn't answering accessibility requests right now` | That one app is busy (other apps still answer); try again in a moment |
| `(partial list: ran out of time or elements ...)` | `get_ui` stopped at its budget (6000 elements, 4 s); the model narrows it with a query |
| `No looks left: this task already used 3` | The planner's screenshot budget is spent; it continues with accessibility or hands over to the screen route |

### Remote control

See the troubleshooting table in [remote.md](remote.md#troubleshooting).

## Permissions asked again after every rebuild

macOS remembers each permission (Accessibility, Screen Recording, Automation, Calendar) for an
app's *designated requirement*, a rule in its code signature that says which builds count as
"the same app".

- **Ad-hoc signed builds** (`--adhoc`, or no certificate in the keychain): the requirement is the
  exact code hash. Every rebuild has a new hash, so macOS sees a brand-new app. Old entries stay
  ticked in System Settings but no longer match, and every permission is asked again.
- **Builds signed with a certificate**: `scripts/build_app.sh` picks one by itself (the Apple
  Development identity, or any valid one whose name isn't an email address). The requirement
  becomes "bundle id `dev.saarthi.app`, signed by this team", which every later build meets.
  The bundled Python is signed the same way (`dev.saarthi.python`). Grants survive rebuilds.

The build prints the identity and the requirement at the end. To check an installed copy:

```bash
codesign -dv --verbose=2 /Applications/Saarthi.app 2>&1 | grep -E 'Authority|TeamIdentifier|Signature'
codesign -d -r- /Applications/Saarthi.app      # designated => identifier "dev.saarthi.app" and anchor apple generic ...
```

`Signature=adhoc` or `designated => cdhash H"..."` means the build will lose its permissions.

**One-time cleanup** after switching from ad-hoc to signed builds: the stale entries left by the
ad-hoc builds can shadow the new one. Remove only Saarthi's entries, then open the new build and
run Setup once (it asks for everything in one sitting):

```bash
tccutil reset Accessibility dev.saarthi.app
tccutil reset ScreenCapture dev.saarthi.app
tccutil reset AppleEvents dev.saarthi.app
tccutil reset Calendar dev.saarthi.app
tccutil reset Microphone dev.saarthi.app
```

Never edit the TCC database by hand. **How to confirm it worked:** after the cleanup and one Setup,
rebuild with `scripts/build_app.sh`, copy the new `Saarthi.app` over the old one, and open it.
Settings → General → *App permissions* should show every app as allowed, and a task like
"add a test meeting today at 5" should run without any macOS prompt.

**Automation has no blanket grant.** macOS asks once per app Saarthi controls with Apple Events
(Calendar, Mail, Chrome…). Only an MDM profile can pre-approve those. That's why Setup has one
"Allow Saarthi to control your apps" button that asks for each installed app one after the other,
and why the planner prefers routes that need no Automation at all: accessibility, keyboard and
mouse input, `open` and the shell, and EventKit for calendar events. The prompts name Saarthi:
the engine and `osascript` run as Saarthi's child processes, and macOS credits their Apple Events
to the app that started them.

### "Saarthi needs permission to control X" during a task

The planner got error -1743 (Apple Events refused) from app X. It says which app, tries a route
that needs no scripting (accessibility, menus, keyboard) and offers System Settings → Privacy &
Security → Automation. On the phone in Fast mode, you can also switch that task to **Screen
control**, which needs no per-app permission.

## Where to look

- `runs/<timestamp>/actions.jsonl`: every action with its input, result, error and timing
- `runs/<timestamp>/summary.json`: the outcome and final message
- `runs/<timestamp>/step_NNN.png`: what the screen route saw, with click markers
- `runs/remote_audit.jsonl`: everything done from the phone
- `saarthi-report`: pass rates and timing across runs
