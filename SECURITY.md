# Security policy

Saarthi can click, type, run shell commands and send email on your Mac, and can be reached from a paired
phone. Security reports are taken seriously.

## Reporting a vulnerability

**Please don't open a public issue.** Report it privately through GitHub:
[Report a vulnerability](https://github.com/dikshantrajput/Saarthi/security/advisories/new).

Include what you found, how to reproduce it, and what an attacker could do with it. You'll get a reply
within 7 days. Once a fix is released, you'll be credited in the advisory, unless you'd rather not be.

## Supported versions

Only the latest release gets security fixes.

## What counts

Especially:

- Anything that lets a risky action (send, delete, buy, `rm`, `sudo`) run **without a click or a tap**,
  including through voice, live voice, prompt injection from a web page or email, or the phone API.
- Reaching the phone server without a paired session, or from outside your own Tailscale network.
- Pairing links or session cookies that can be reused, guessed or stolen.
- The API key leaving the Mac (the phone should only ever get a 60-second client key).
- Reading password fields, or storing secrets in memory or logs.

Out of scope: problems that need someone who already controls your unlocked Mac, your Tailscale
account and a fresh pairing link; plain-HTTP `--lan` mode, which is documented as unencrypted and for
testing only; and bugs in Tailscale, OpenAI or Anthropic themselves (report those to them).

How the phone remote is protected is described in [docs/remote.md](docs/remote.md#security).
