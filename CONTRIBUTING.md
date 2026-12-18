# Contributing to Saarthi

Thanks for helping. Bug reports, fixes, docs and new rules or tools are all welcome.

## Before you start

- **Small fix or docs change:** open a pull request directly.
- **New feature or a change to how a route works:** open an issue first, so we can agree on the
  approach before you spend time on it.
- **Security problem:** don't open an issue. See [SECURITY.md](SECURITY.md).

## Set up

You need a Mac with Apple Silicon, macOS 13 or later, and Python 3.10+.

```bash
git clone https://github.com/dikshantrajput/Saarthi.git
cd Saarthi
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,remote,claude]"
```

To try your change for real, add your own OpenAI key to a `.env` file (copy `.env.example`), and give
your terminal Accessibility permission (see [Run from source](README.md#run-from-source-command-line)). The tests don't need
either.

To build the menu-bar app: `scripts/build_app.sh` (details in [docs/mac-app.md](docs/mac-app.md#build-it)).

## Check your change

Run these from the project folder before opening a pull request. CI runs the same.

```bash
python -m unittest discover -s tests -v
ruff check saarthi tests
```

The tests make **no API calls** and never touch your Mac (the remote tests use a local server). Keep it
that way: put fakes in `tests/fakes.py` rather than calling OpenAI or Anthropic. A test that needs a
real key or real clicks belongs in `scripts/` as a manual check.

## What a good pull request looks like

- One change per pull request, with a sentence on what it does and why.
- A test for a bug fix or a new behaviour.
- Docs updated when behaviour changes: `README.md`, `docs/*.md`, and the landing page copy in
  `site/index.html` if it describes the feature.
- **Safety first.** Anything that sends, deletes, buys or runs `rm`/`sudo` must still ask for a click or
  a tap, even with auto-approve on. Changes that weaken a safety check won't be merged.
- **Cheapest route first.** Prefer a rule, AppleScript, shell command or the accessibility tree over a
  screenshot. Screenshots are the last resort.

## Style

- Python: `ruff` settings in `pyproject.toml` (line length 120).
- Swift: match the surrounding code.
- User-facing text: short plain sentences. Say what happened and what to do next.

## Licence

By contributing, you agree that your contribution is licensed under the [MIT License](LICENSE), the
same as the rest of the project.

Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).
