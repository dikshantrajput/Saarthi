<div align="center">

<img src="site/assets/img/icon-192.png" width="96" alt="Saarthi's pony mascot">

# Saarthi

**Say it. Saarthi does it.**

The open-source AI agent that gets things done in your Mac's own apps.<br>
Type it, say it, or send it from your phone. It asks before anything risky.

[![CI](https://github.com/dikshantrajput/Saarthi/actions/workflows/ci.yml/badge.svg)](https://github.com/dikshantrajput/Saarthi/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![macOS 13+ · Apple Silicon](https://img.shields.io/badge/macOS-13%2B%20·%20Apple%20Silicon-lightgrey)

**[⬇ Download for Mac](https://github.com/dikshantrajput/Saarthi/releases/latest/download/Saarthi.dmg)** ·
[Website](https://saarthi.run) · [Get started](#get-started) · [Phone remote](docs/remote.md) · [All features](docs/usage.md) · [How it works](docs/how-it-works.md)

<!-- LAUNCH VIDEO: paste the YouTube link here once it is uploaded, e.g.
**[▶ Watch the launch video (90 s)](https://youtu.be/VIDEO_ID)**
-->

<img src="docs/media/launch.gif" width="860" alt="Saarthi fills in its own Product Hunt launch page: it types the name, tagline and description, uploads seven images, then stops and leaves the launch button to a person">

<sub>Saarthi filling in its own Product Hunt page, then stopping before the launch button. Real recording, sped up where marked.</sub>

</div>

## Why Saarthi

*Saarthi* (सारथी) is Hindi for charioteer. You decide where to go; it holds the reins.

| | |
|---|---|
| **Works in the apps you have** | Mail, Calendar, Notes, Finder, your browser. It reads them through macOS accessibility, so most tasks need no screenshots. |
| **Asks first** | Sending, deleting, buying, `rm` and `sudo` always wait for your click or tap. A spoken "yes" doesn't count. |
| **Runs from your phone** | Give it a task, watch your Mac's screen live, approve or stop it, over your own private network. |
| **Type or talk** | English, Hindi and Hinglish. Interrupt it, follow up, change your mind mid-task. |
| **Yours** | MIT licensed, your own OpenAI key, no subscription. No Saarthi server, account or analytics. |

An open-source alternative to OpenAI's Skydive: no ChatGPT plan needed.

**Things to try**

```text
Reply to Priya that Friday works
Read my three unread emails
Add a design review tomorrow at noon
Find the final report and attach it to an email to Rahul
Volume to forty
```

## Run your Mac from your phone

<div align="center">
<img src="docs/media/phone.gif" width="860" alt="On a phone: typing a task for the Mac, watching the Mac's screen live, and getting the answer that the launch is ready to schedule">
</div>

Pair your phone once, then send a task from anywhere, watch the screen, and tap to approve or stop. It connects
straight to your Mac over your own [Tailscale](https://tailscale.com) network, with nothing exposed to the
public internet. **[Set it up →](docs/remote.md)**

## Get started

**You need:** a Mac with Apple Silicon (M1 or later) on macOS 13 or later, and an
[OpenAI API key](https://platform.openai.com/api-keys).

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

Stuck? [Troubleshooting](docs/troubleshooting.md) lists every message and its fix.

### Run from source (command line)

The engine is a Python package with a `saarthi` command. Requires macOS and Python 3.10+.

```bash
git clone https://github.com/dikshantrajput/Saarthi.git && cd Saarthi
python3 -m venv .venv
source .venv/bin/activate
pip install -e .            # extras: [remote] QR code for pairing, [claude] Claude screen route, [dev] ruff
cp .env.example .env        # then add your OPENAI_API_KEY
```

Open a new terminal later? Run `source .venv/bin/activate` in the project folder first, or call
`.venv/bin/saarthi` directly. All settings are in [Configuration](docs/usage.md#configuration).

Give the app you run it from (Terminal, iTerm, VS Code) these permissions in
**System Settings → Privacy & Security**, then restart that app:

- **Accessibility**: to read UI elements and send clicks and keys. Without it, input is silently ignored.
- **Screen Recording**: only needed for the screen route.

## You stay in charge

<img src="docs/media/safety.jpg" width="860" alt="The phone asks: Send the email to Rahul with Project-Report.pdf attached? Allow, Skip or Stop task">

- **Risky steps stop and ask**, in a plain sentence, even with auto-approve on.
- **Stop any time:** press Stop, or say "stop".
- **Password fields are never read.**
- **See what it did:** every task ends with a receipt: the route, the time, the model calls and the screenshots.

## How it works

Saarthi tries the cheapest reliable route first, and moves to the next only when it has to.

| Route | What it uses | AI? | Typical time |
|---|---|---|---|
| 1. Rules | fixed phrases → `open`, AppleScript, `pmset` | no | milliseconds |
| 2. Recipes | replays a task that worked before | no | about a second |
| 3. Planner | shell, AppleScript, Shortcuts, menus, the accessibility tree; at most 3 looks at the screen | yes | 5–30 s |
| 4. Screen | screenshots plus mouse and keyboard | yes | 30 s or more |

In our own run logs, the median task done through accessibility used about a tenth of the tokens of one driven by
screenshots. It's a small sample: [the numbers and the caveats](docs/how-it-works.md#screenshots-only-when-needed).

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

There's no Saarthi server, account or analytics. Your task, and what's in the window it's working on, go to
the AI model you chose. Screenshots go only when it has to look, unless you pick Screen control mode, which uses
them throughout. The phone remote works over your own Tailscale network, or your Wi-Fi if you choose `--lan`
([how it's secured](docs/remote.md#security)).

## Docs

| | |
|---|---|
| [Using Saarthi](docs/usage.md) | commands, modes, voice, live conversations, memory, every setting |
| [Mac app](docs/mac-app.md) | the menu-bar app, building and signing it |
| [Phone remote](docs/remote.md) | pairing, live view, approvals, security |
| [How it works](docs/how-it-works.md) | the four routes, the planner, project layout |
| [Troubleshooting](docs/troubleshooting.md) | every error message and what to do |

## Contributing

Bug reports, fixes and new rules or tools are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md), and
please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

```bash
pip install -e ".[dev]"
python -m unittest discover -s tests -v    # no API calls, never touches your Mac
ruff check saarthi tests
```

Found a security problem? Please report it privately: [SECURITY.md](SECURITY.md).
If Saarthi saves you some time, a ⭐ helps other people find it.

## License

[MIT](LICENSE) © 2026 Dikshant Rajput. Third-party packages keep their own licences:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Saarthi isn't affiliated with Apple, OpenAI, Anthropic,
Tailscale or Product Hunt.
