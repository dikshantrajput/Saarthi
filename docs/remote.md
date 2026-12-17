# Remote control from your phone

`saarthi serve` runs a small web server on your Mac and gives your phone a control page:
- **Tasks:** type a task, or speak it. The Mac transcribes it; English, Hindi and Hinglish work.
- **Live view:** watch the Mac's screen, about one frame a second.
- **Approvals:** allow or deny risky steps.
- **STOP:** halt the current task at any time.

The phone reaches the Mac through [Tailscale](https://tailscale.com). Tailscale is a private,
encrypted network between your own devices, so it works from anywhere, with no router setup and
nothing exposed to the public internet.

```
phone (Safari/Chrome) ──HTTPS over Tailscale──▶ tailscale serve ──▶ saarthi serve (127.0.0.1:8765) ──▶ your Mac
```

- [Requirements](#requirements)
- [Set up Tailscale (once)](#set-up-tailscale-once)
- [Start the server and pair your phone](#start-the-server-and-pair-your-phone)
- [Test it end to end](#test-it-end-to-end)
- [Quick test on your Wi-Fi without Tailscale](#quick-test-on-your-wi-fi-without-tailscale)
- [Voice](#voice)
- [Push alerts](#push-alerts-optional)
- [Security](#security)
- [While you're away](#while-youre-away)
- [Stop, log out, clean up](#stop-log-out-clean-up)
- [Troubleshooting](#troubleshooting)

## Requirements

- saarthi installed and working locally. See the [README](../README.md); `saarthi --dry-run "volume 30"` should work.
- The app that runs Saarthi (Terminal, iTerm or VS Code) has **Accessibility** and **Screen
  Recording** permission (System Settings → Privacy & Security). Restart it after granting them.
- A free Tailscale account. The Personal plan covers one person's phone and Mac.
- Optional: `pip install -e ".[remote]"` so the pairing link is also shown as a QR code.

## Set up Tailscale (once)

1. **Mac:** install Tailscale from [tailscale.com/download](https://tailscale.com/download) or the Mac
   App Store. Open it, click **Log in** in the menu bar, and sign in. Allow the VPN configuration
   when macOS asks.
2. **Phone:** install Tailscale from the App Store or Play Store, sign in with the **same account**,
   and turn the switch on. It should say *Connected* and list your Mac.
3. **Turn on HTTPS:** go to [login.tailscale.com/admin/dns](https://login.tailscale.com/admin/dns),
   check that **MagicDNS** is on, and click **Enable** under **HTTPS Certificates**. HTTPS is required
   for the phone's microphone and for secure cookies.
4. **Protect the account:** turn on two-factor authentication for the Google, Microsoft or GitHub
   account you sign in with. Anyone who controls that account can add devices to your network.
   Optionally, turn on **Tailnet Lock** in the admin console, so new devices need approval from one
   you already have.
5. **Check:**
   ```bash
   /Applications/Tailscale.app/Contents/MacOS/Tailscale status    # lists the Mac and the phone
   ```

## Start the server and pair your phone

```bash
cd ~/javris/computer-agent && source .venv/bin/activate
saarthi serve --tailscale --allow-user you@example.com          # the email you sign in to Tailscale with
```

It prints something like:

```
saarthi remote on https://your-mac.tail1234.ts.net   (0 paired device(s))
Pair your phone (link works once, for 10 minutes):
  https://your-mac.tail1234.ts.net/pair?code=...
<QR code>
```

- The first time, Tailscale may print a link to **enable Serve** for your network. Open it, approve, and run the command again.
- On the phone, scan the QR code or open the link. The first load can take 10–20 s while the certificate is issued.
- Press **Enter** in the terminal for a new pairing link, for example for a second device.
- To use it like an app: in Safari, Share → **Add to Home Screen**. A Home Screen app keeps its own
  cookies, so open it and paste a fresh pairing link (or just the code) into the box it shows.

Useful options:

| Option | Default | What it does |
|---|---|---|
| `--allow-user EMAIL` | none | Only this Tailscale login may connect (repeatable). Recommended. |
| `--approval-timeout S` | 120 | An unanswered approval counts as "no" after this many seconds |
| `--max-per-hour N` | 30 | Tasks the phone may start per hour |
| `--auto` | off | Pre-ticks "auto-approve safe actions" on the phone |
| `--no-live-view` | off | Never send screenshots to the phone |
| `--port N` | 8765 | Local port (`SAARTHI_PORT`) |
| `--revoke-all` | | Log out every paired device and exit |

## Test it end to end

Turn **Wi-Fi off on the phone**, so it uses mobile data. That proves it works from outside your
network. Keep the Mac's lid open and the Mac on power.

| # | On the phone | Expected |
|---|---|---|
| 1 | Open the page | Green dot; your Mac's frontmost app at the top |
| 2 | Tick **Dry run**, run `search youtube for lofi beats` | A log line saying what it *would* do; nothing happens on the Mac |
| 3 | Untick it, run `volume 20` | Volume changes immediately (a rule: no AI) |
| 4 | Turn on **Live**, tick **Auto-approve**, run `show me the wifi settings` | Wi-Fi settings open; you see them in live view |
| 5 | Answer **Yes** to "Did it work?", then run step 4 again | The log shows `[recipe] replaying ... no AI` |
| 6 | On the Mac: `echo hi > ~/Desktop/saarthi-test.txt`. On the phone: `delete saarthi-test.txt from my Desktop` | An approval card with ⚠, even with auto-approve on. **Stop task**: the file stays. Run again, **Allow**: it's deleted. |
| 7 | Run `open excalidraw.com in chrome and draw a house`, watch Live, press **STOP** | Stops before its next step |
| 8 | Tap **🎤**, say "notes kholo", tap again | "Heard you. Running in 3s…" with your words in the box; then Notes opens. Repeat and tap **Cancel**: nothing runs |
| 8b | Repeat step 6 with auto-approve on, tap 🎤, say "yes" | "needs a click or a tap", the card stays. Tap **Allow** to run it |
| 8c | Run a long task, tap 🎤, say "stop" | It stops before its next step |
| 9 | Lock the Mac (Ctrl+Cmd+Q), run `volume 30` and `what's my battery level` | A 🔒 warning; commands may still work, clicks won't |
| 10 | Open an old pairing link again | "Pairing link expired or already used" |

Afterwards, on the Mac: `tail runs/remote_audit.jsonl` shows everything the phone did, and
`saarthi-report` shows the results per route.

## Quick test on your Wi-Fi without Tailscale

```bash
saarthi serve --lan
```

It serves plain HTTP on the Mac's Wi-Fi address (for example `http://192.168.1.2:8765`) to a phone on
the **same Wi-Fi**. If macOS asks whether Python may accept incoming connections, click Allow.
This mode is for testing at home only:
- No encryption: anyone on the same network can read the traffic, including the login cookie.
- Only private (home network) addresses may connect, and `--allow-user` isn't available, because the Tailscale login header could be faked.
- Phones paired this way are logged out after 12 hours, and their logins are refused when the server isn't in LAN mode.
- The page's 🎤 button needs HTTPS (browsers only give the microphone to secure pages); use the
  keyboard's dictation key instead.

## Voice

Tap **🎤** and speak, then tap again to send. You can also hold it and let go. Recordings stop by
themselves after 30 s.
- The page records with `MediaRecorder` (WebM/Opus on Chrome and Android, MP4/AAC on iPhone Safari)
  and uploads it to `POST /api/voice` on your Mac. **The Mac transcribes it** with OpenAI
  `gpt-transcribe`, so the API key never reaches the phone.
- **A task** shows in the box with "Running in 3s…". **Cancel**, or editing the text, stops it from
  running.
- **"Stop"** ("ruko", "bas") stops a running task. **"Yes" / "no"** ("haan", "nahi") answer a *safe*
  approval. **A risky approval (⚠) refuses any spoken answer: it needs a tap.** The Mac enforces this,
  for `/api/voice` and for `/api/answer` with `"via": "voice"`.
- **Result card:** when a task ends, the page shows the answer (for a question: a short list), or the
  summary, or the error with one thing to try, plus a receipt (route, time, model calls, screenshots).
  ⧉ copies it, 🔈 reads it all aloud. The steps show in plain words; the raw log is under **Details**.
- **Spoken replies** (`speechSynthesis`, Indian English voice when the phone has one), the same rules as
  the Mac app. **Speak** at the bottom of the page:
  - *when it matters* (default): approval questions and errors, always; the answer to a question (up
    to 3 items, then "the rest is on screen"), or a reply ("hey") in full; for tasks from the phone,
    a few words about the result ("Here's Magnus Carlsen."), since you can't see the Mac. Never the
    app, browser or clicks. Lines that aren't worth words get the chime instead.
  - *after every task*, or *never*.

  While a task from the phone runs, milestones come a little more often than at the Mac (the
  *chatty* timing), still about the goal ("Getting your inbox"), never the steps.
- **Follow-ups:** sometimes one short line after the result: an offer ("Want me to open his latest
  game?") or one fact. It shows under the result; **Yes, do it** runs the offer (with the usual
  approvals), or tap 🎤 and say "yes" within 30 s. *Follow-ups* (on, offers only, off) is at the
  bottom of the page, shared with the Mac. `GET /api/state` has `"followups"`; `POST /api/narrator`
  takes `{"followups": "on" | "offers" | "off"}`.

  It never reads the log or the steps, says nothing for a task you stopped, and stops talking when a
  task starts, you press STOP, or you start recording. 🔈 at the top mutes it. On iPhone, speech works
  after you've tapped Run, 🎤 or 🔈 once on the page.
- **Cost:** $0.0045 per minute of audio (OpenAI pricing, Dec 2026); a 3-second command is about
  $0.0002. The server allows 120 recordings an hour. `runs/voice_usage.jsonl` on the Mac logs
  seconds and estimated cost per recording.
- Approval cards lead with a plain question ("Delete a.txt from the Desktop?"); the exact call is
  under **Exact step**.

## Live voice

The same conversation as the Mac app's live voice, on the phone: tap **〰 Live** (it needs a tap to start,
on iPhone especially), talk, interrupt, ask follow-ups. **Hang up** ends it, and so does a minute of quiet.
- **How it connects:** the page asks the Mac for a call (`POST /api/live/start`: same cookie, custom
  header, origin check and rate limits as other POSTs, plus 20 calls an hour). The Mac mints a
  **short-lived client key** (60 seconds, enough to open one call) with Saarthi's instructions and tools
  inside it. The phone then talks to OpenAI directly over **WebRTC**. **Your real API key never leaves the Mac.**
- **Tool calls** arrive on the WebRTC data channel and go to the usual endpoints: `/api/task` (`"via":
  "live"`: a follow-up like "reply to that one" is fine, the engine resolves it), `/api/stop`, `/api/answer` (`"via": "voice"`) and
  `/api/state`. Whatever the Mac answers is what the voice model hears.
- **Approvals:** the question is read aloud. A safe step can be answered by voice; **a risky one needs a
  tap**: Saarthi says "this one needs a tap; it's on your phone", plays three beeps, and the usual card
  is on the page.
- **Earbuds on a bus** work the same way. The phone's own echo cancellation keeps Saarthi from hearing itself.
- **Keep the page open.** The page keeps the screen awake (Wake Lock API; on older browsers, a silent
  video). **On an iPhone, locking the phone or switching apps ends the call**, because iOS stops the
  microphone. The page says so under the call.
- **One call at a time:** starting live here ends the Mac's call, and the other way round.
- **Cost:** the same as on the Mac (about 2–4 cents a minute on the default model). The page shows this
  call and today; the daily limit (Mac settings, 30 minutes by default) is shared.
- **Privacy:** the mic is open only during the call; nothing is recorded. The transcript lives in the
  page until you hang up.

If live can't start, the page says why: no API key on the Mac, microphone blocked (iPhone: Settings →
Safari → Microphone), OpenAI unreachable or the model unavailable, or today's limit reached. Push to
talk and typing still work. If the connection drops mid-call, it chimes and says "Lost the connection".

`saarthi serve` on its own takes the model, voice and limit from `SAARTHI_LIVE_MODEL`,
`SAARTHI_LIVE_VOICE` and `SAARTHI_LIVE_CAP_MIN`; with the Mac app, its Settings → Live apply.

## Conversation and memory

The phone shares the Mac's conversation: the last few tasks from the phone, the Mac, push to talk and live
voice. Start on the Mac, then say "and send it to Rahul" on the phone ten minutes later.
- The earlier tasks show above the result (💻 marks one from the Mac), newest at the bottom. A follow-up
  shows what it was taken to mean ("→ exit full screen").
- **New conversation** (above the thread, or in **Memory** at the bottom) clears it everywhere; so does
  saying "new conversation", "forget that" or "start over". It also ends after 30 minutes without a task.
  It's kept in the Mac's memory only, never on disk.
- **Memory** lists the facts you asked Saarthi to remember, adds one, or forgets one. Passwords, codes and
  card numbers are refused. They're stored on the Mac (`~/.config/saarthi/memory.json`, mode 600).
- API: `/api/state` has `conversation` (the turns) and `memory` (the facts, or null when off).
  `POST /api/conversation {"clear": true}`; `POST /api/memory {"op": "add" | "edit" | "remove" | "clear" |
  "list", "text", "id"}`. The audit log records a clear or a memory change, never the fact's text.

## Modes

The chip at the top right shows how this phone's tasks run: **Fast**, **Show me** or **Screen control**
(the same three as the Mac, [mac-app.md](mac-app.md#how-saarthi-works-fast-show-me-screen-control)). Tap it
for the list, each with a one-line why. The choice is kept per phone and sent with each of its tasks. It
never changes the Mac's own setting, and tasks typed on the Mac keep using that.

- **One-time card.** While the Mac is in Fast and this phone hasn't chosen, a card suggests Screen
  control: you can watch every step here, and it never stops for app permissions on the Mac (slower,
  costs a bit more). **Use Screen control** or **Keep Fast**; it doesn't come back on that phone.
- **Watching a Screen control task.** Live view turns on for the task, and each step adds its screenshot
  with the click marked and a caption ("Step 3 · click New Event"). Tap a thumbnail to look back.
- **Permission prompts.** If a Fast task makes the Mac ask for permission to control an app, the phone
  shows it with **Switch to Screen control**, which stops the task and runs it again that way (also offered
  after a task ended because an app was turned off). Or approve the prompt on the Mac.
- The result's receipt starts with the mode: "Screen control · 6 steps · 48 s".
- API: `/api/state` has `mode`, `mode_chosen`, `mac_mode`, `mode_card` and `modes` (id, name, why,
  recommended). `POST /api/mode {"mode": "fast" | "show" | "screen"}` or `{"card": "seen"}`;
  `POST /api/task` accepts `"mode"`; `POST /api/switch {"mode": "screen"}` reruns the running task.
  Events: `mode`, `frame` (`n`, `caption`, `url` → `GET /api/frame/<id>.jpg`, the last 40 kept) and
  `permission` (`app`, `state`: asking | denied, `text`).

## Push alerts (optional)

To get an alert when an approval is waiting or a task finishes, even with the page closed:
1. Install the [ntfy](https://ntfy.sh) app on your phone and subscribe to a long random topic name
   (anyone who knows the name can read the topic).
2. Add `SAARTHI_NTFY_URL=https://ntfy.sh/<that-topic>` to `.env` and restart the server.

Alerts only say "Approval needed" or "Task finished", because the public ntfy server can read them.
`--ntfy-details` adds what the action is. Tapping the alert opens the page.

## Security

| Layer | What it does |
|---|---|
| Network | The server listens on `127.0.0.1` only. `tailscale serve` publishes it over HTTPS to your own devices only, never the internet; no router ports to open. |
| Encryption | Tailscale uses WireGuard between your devices; its relays only pass along data they can't read. |
| Pairing | A one-time link (10 minutes, single use) gives the browser a random session cookie that the page's scripts can't read (`HttpOnly; SameSite=Strict; Secure`). Only a SHA-256 hash is stored, in `~/.config/saarthi/remote_sessions.json` (mode 600). Logins expire after 30 days of non-use. |
| Who | `--allow-user` also requires your Tailscale login on every request. |
| Cross-site | Commands must carry a custom header and come from the page's own origin, so other websites can't trigger them. |
| Actions | Risky actions (delete, send, buy, `rm`, `sudo`, ...) always need a tap, even with auto-approve; no answer = no. A spoken "yes" never counts. |
| Voice | `/api/voice` has the same cookie, custom header and origin checks as other POSTs. Audio types are WebM, MP4, M4A, Ogg, WAV and MP3; at most 3 MB and 60 s; 120 an hour. It's transcribed on the Mac; the key stays there. |
| Live voice | `/api/live/*` has the same checks as other POSTs, plus 20 calls an hour and the daily minutes cap. The phone gets a client key that expires in 60 s and only opens a Realtime call with Saarthi's own instructions and tools. The page may connect to `api.openai.com` and nowhere else (Content-Security-Policy). |
| Limits | One task at a time; 30 tasks per hour. Each task is capped at 15 planner calls and 30 screen calls. |
| Audit | Pairing, every task, every answer and every Stop go to `runs/remote_audit.jsonl`. |
| Privacy | Live view only while you have it on; `--no-live-view` turns it off. Password fields are never read. |
| Page | A strict Content-Security-Policy, no third-party scripts, and server text is never inserted as HTML. |

What it doesn't protect against: someone who controls your Tailscale login account *and* gets a
pairing link from your terminal, or someone with your unlocked phone and an active session. To end
every session, use `--revoke-all`.

Before leaving it running, set a monthly spending limit in OpenAI's billing settings.

## While you're away

- **The Mac must be awake and online.** The server stops the Mac from sleeping while idle, and
  wakes the display during a task. A **closed lid still sleeps**, unless the Mac is on power with an
  external display. To be sure, keep the lid open and the Mac plugged in.
- **Locked screen:** clicks, typing and screenshots can't reach apps. Rules, shell commands and
  AppleScript may still work, so the screen route is skipped for that task. Saarthi will not type
  your password.
- **Stop** takes effect before the next step. A model call that's already in flight (a few seconds) finishes first.

## Stop, log out, clean up

- **Stop the server:** Ctrl+C in its terminal. This also removes the `tailscale serve` entry.
  Check with `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve status`.
- **Log out one phone:** "Log out this phone" at the bottom of the page.
- **Log out everything:** `saarthi serve --revoke-all`.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Tailscale isn't installed` | Install it on the Mac; the server looks in `/Applications/Tailscale.app` and on your PATH. |
| `Tailscale is installed but not connected` | Open Tailscale from the menu bar and log in. |
| `` `tailscale serve` failed `` | Turn on HTTPS Certificates and MagicDNS (setup step 3). If it printed a link to enable Serve, open it. |
| Phone page doesn't load | Tailscale on the phone must say Connected and list the Mac. Wait ~20 s on first load. |
| `http://127.0.0.1:...` link doesn't open on the phone | That address means "this device". Use `--tailscale` (or `--lan` at home). |
| "Pairing link expired or already used" | Press Enter in the server terminal for a new link. |
| "not paired" after adding to Home Screen | Home Screen apps have separate cookies: paste a fresh pairing link into the page. |
| "this Tailscale user is not allowed" | `--allow-user` doesn't match your login exactly; `runs/remote_audit.jsonl` shows the login it saw. |
| Live view: "Screen Recording permission is missing" | Grant Screen Recording to your terminal app and restart it. |
| Approvals never appear | Untick **Dry run**; safe actions with auto-approve on don't ask. |
| "a task is already running" | Press STOP or wait; only one task runs at a time. |
| "limit of 30 tasks per hour" | Wait, or restart with `--max-per-hour`. |
| 🎤 button missing | Plain-HTTP LAN mode (the mic needs HTTPS), or the browser can't record. The note under the box says which. |
| "Voice needs an OpenAI API key on the Mac" | Add the key on the Mac. The phone always uses OpenAI, even if the app is set to Apple's recognizer. |
| "microphone: permission denied" | iPhone: Settings → Safari → Microphone → Ask or Allow, then reload. |
| Said "yes" but the ⚠ card stayed | That's the rule: risky steps need a tap. |

Errors from the agent itself (API key, model, permissions) are listed in [troubleshooting.md](troubleshooting.md).
