# Changelog

Notable changes to Saarthi. Versions follow [Semantic Versioning](https://semver.org); the version lives
in `saarthi/__init__.py`.

## [Unreleased]

## [0.2.0] - first public release

### Added

- **Four routes, cheapest first:** fixed rules, saved recipes, the planner (shell, AppleScript, Shortcuts,
  menus, accessibility tree, at most 3 looks at the screen) and full screen control (OpenAI or Claude
  computer use).
- **Menu-bar app** for macOS 13+ on Apple Silicon: Option + Space to type, hold to speak, a floating
  strip with the pony mascot, and the Fast, Show me and Screen control modes.
- **Voice:** push to talk in English, Hindi and Hinglish; live voice conversations; spoken replies.
- **Phone remote** over Tailscale: give tasks, watch the screen, answer approvals, and stop a task.
- **Safety:** sending, deleting, buying, `rm` and `sudo` always need a click or a tap, even with
  auto-approve on; password fields are never read.
- **Memory and conversation** shared across the Mac, push to talk, live voice and the phone.
- `saarthi-report`: pass rate, time and cost per route and model.

[Unreleased]: https://github.com/dikshantrajput/Saarthi/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/dikshantrajput/Saarthi/releases/tag/v0.2.0
