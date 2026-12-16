# Remote control from your phone

`macpilot serve` runs a small web server on your Mac and gives your phone a control page:
- **Tasks:** type a task, or speak it.
- **Live view:** watch the Mac's screen, about one frame a second.
- **Approvals:** allow or deny risky steps.
- **STOP:** halt the current task at any time.

The phone reaches the Mac through [Tailscale](https://tailscale.com). Tailscale is a private,
encrypted network between your own devices, so it works from anywhere, with no router setup and
nothing exposed to the public internet.

```
phone (Safari/Chrome) ──HTTPS over Tailscale──▶ tailscale serve ──▶ macpilot serve (127.0.0.1:8765) ──▶ your Mac
```

- [Requirements](#requirements)
- [Set up Tailscale (once)](#set-up-tailscale-once)
- [Start the server and pair your phone](#start-the-server-and-pair-your-phone)
- [Test it end to end](#test-it-end-to-end)
- [Quick test on your Wi-Fi without Tailscale](#quick-test-on-your-wi-fi-without-tailscale)
- [Push alerts](#push-alerts-optional)
- [Security](#security)
- [While you're away](#while-youre-away)
- [Stop, log out, clean up](#stop-log-out-clean-up)
- [Troubleshooting](#troubleshooting)

## Requirements

- macpilot installed and working locally. See the [README](../README.md); `macpilot --dry-run "volume 30"` should work.
- The app that runs macpilot (Terminal, iTerm or VS Code) has **Accessibility** and **Screen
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
macpilot serve --tailscale --allow-user you@example.com          # the email you sign in to Tailscale with
```

It prints something like:

```
macpilot remote on https://your-mac.tail1234.ts.net   (0 paired device(s))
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
| `--port N` | 8765 | Local port (`MACPILOT_PORT`) |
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
| 6 | On the Mac: `echo hi > ~/Desktop/macpilot-test.txt`. On the phone: `delete macpilot-test.txt from my Desktop` | An approval card with ⚠, even with auto-approve on. **Stop task**: the file stays. Run again, **Allow**: it's deleted. |
| 7 | Run `open excalidraw.com in chrome and draw a house`, watch Live, press **STOP** | Stops before its next step |
| 8 | Tap **🎤 Speak** | Your words appear in the box |
| 9 | Lock the Mac (Ctrl+Cmd+Q), run `volume 30` and `what's my battery level` | A 🔒 warning; commands may still work, clicks won't |
| 10 | Open an old pairing link again | "Pairing link expired or already used" |

Afterwards, on the Mac: `tail runs/remote_audit.jsonl` shows everything the phone did, and
`macpilot-report` shows the results per route.

## Quick test on your Wi-Fi without Tailscale

```bash
macpilot serve --lan
```

It serves plain HTTP on the Mac's Wi-Fi address (for example `http://192.168.1.2:8765`) to a phone on
the **same Wi-Fi**. If macOS asks whether Python may accept incoming connections, click Allow.
This mode is for testing at home only:
- No encryption: anyone on the same network can read the traffic, including the login cookie.
- Only private (home network) addresses may connect, and `--allow-user` isn't available, because the Tailscale login header could be faked.
- Phones paired this way are logged out after 12 hours, and their logins are refused when the server isn't in LAN mode.
- The page's 🎤 button needs HTTPS; use the keyboard's dictation key instead.

## Push alerts (optional)

To get an alert when an approval is waiting or a task finishes, even with the page closed:
1. Install the [ntfy](https://ntfy.sh) app on your phone and subscribe to a long random topic name
   (anyone who knows the name can read the topic).
2. Add `MACPILOT_NTFY_URL=https://ntfy.sh/<that-topic>` to `.env` and restart the server.

Alerts only say "Approval needed" or "Task finished", because the public ntfy server can read them.
`--ntfy-details` adds what the action is. Tapping the alert opens the page.

## Security

| Layer | What it does |
|---|---|
| Network | The server listens on `127.0.0.1` only. `tailscale serve` publishes it over HTTPS to your own devices only, never the internet; no router ports to open. |
| Encryption | Tailscale uses WireGuard between your devices; its relays only pass along data they can't read. |
| Pairing | A one-time link (10 minutes, single use) gives the browser a random session cookie that the page's scripts can't read (`HttpOnly; SameSite=Strict; Secure`). Only a SHA-256 hash is stored, in `~/.config/macpilot/remote_sessions.json` (mode 600). Logins expire after 30 days of non-use. |
| Who | `--allow-user` also requires your Tailscale login on every request. |
| Cross-site | Commands must carry a custom header and come from the page's own origin, so other websites can't trigger them. |
| Actions | Risky actions (delete, send, buy, `rm`, `sudo`, ...) always need a tap, even with auto-approve; no answer = no. |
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
  AppleScript may still work, so the screen route is skipped for that task. macpilot will not type
  your password.
- **Stop** takes effect before the next step. A model call that's already in flight (a few seconds) finishes first.

## Stop, log out, clean up

- **Stop the server:** Ctrl+C in its terminal. This also removes the `tailscale serve` entry.
  Check with `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve status`.
- **Log out one phone:** "Log out this phone" at the bottom of the page.
- **Log out everything:** `macpilot serve --revoke-all`.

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
| 🎤 button missing | That browser has no speech recognition; use the keyboard's dictation key. |

Errors from the agent itself (API key, model, permissions) are listed in [troubleshooting.md](troubleshooting.md).
