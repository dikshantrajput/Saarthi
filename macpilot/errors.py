"""Turn exceptions into one plain sentence with what to do about it.

API errors (bad key, unknown model, no credits, no internet) end the task with this message
instead of a traceback, and they never fall through to the screen route, which would hit the
same error and cost more."""

from __future__ import annotations

import os

API_TIMEOUT = float(os.environ.get("MACPILOT_API_TIMEOUT", "90"))  # seconds per model call
API_RETRIES = 3  # the SDK retries connection errors, 408/409/429 and 5xx with backoff


def in_app() -> bool:
    """True when the engine runs inside the Saarthi menu-bar app (set by the app for its child process)."""
    return os.environ.get("MACPILOT_APP") == "1"


class FatalError(Exception):
    """An error that retrying or another route won't fix (e.g. a missing permission)."""


def is_api_error(e: BaseException) -> bool:
    mod = type(e).__module__ or ""
    return mod.startswith(("openai", "anthropic"))


def _provider(e: BaseException) -> tuple[str, str]:
    if (type(e).__module__ or "").startswith("anthropic"):
        return "Anthropic", "ANTHROPIC_API_KEY (or run `ant auth login`)"
    return "OpenAI", "OPENAI_API_KEY"


def friendly(e: BaseException, model: str | None = None) -> str:
    name = type(e).__name__
    who, key = _provider(e)
    msg = str(getattr(e, "message", "") or e)
    low = msg.lower()
    m = f" {model!r}" if model else ""

    if isinstance(e, FatalError):
        return str(e)
    if name in ("OpenAIError", "AnthropicError") and ("api_key" in low or "api key" in low or "auth" in low):
        if in_app() and who == "OpenAI":
            return "No OpenAI API key found. Add it in Saarthi Settings (menu-bar icon > Settings)."
        return f"No {who} API key found. Put {key} in the .env file in the project folder."
    if name == "AuthenticationError":
        where = "the key in Saarthi Settings" if in_app() and who == "OpenAI" else f"{key} in .env"
        return f"{who} rejected the API key (401). Check {where}; it may be revoked or mistyped."
    if name == "PermissionDeniedError":
        return f"{who} says this key can't use that (403). The project may lack access to the model{m}."
    if name == "NotFoundError":
        fix = "Pick another model in Saarthi Settings." if in_app() else \
            "Set another model with OPENAI_MODEL in .env or --model."
        return f"{who} doesn't know the model{m}, or this key can't use it (404). {fix}"
    if name == "RateLimitError":
        if "quota" in low or "billing" in low or "credit" in low:
            return f"{who} account is out of credits or over its spending limit. Check billing on the {who} dashboard."
        return f"{who} rate limit hit, even after retries. Wait a minute and try again."
    if name == "BadRequestError":
        if "model" in low and ("support" in low or "not" in low):
            return f"The model{m} can't do this request ({msg[:160]}). Try another model."
        return f"{who} refused the request as invalid: {msg[:200]}"
    if name in ("APITimeoutError",):
        return f"{who} didn't answer within {API_TIMEOUT:.0f}s (after retries). Try again; set MACPILOT_API_TIMEOUT to wait longer."
    if name == "APIConnectionError":
        return f"Can't reach {who}. Check this Mac's internet connection (retried {API_RETRIES} times)."
    if name in ("InternalServerError", "ServiceUnavailableError", "OverloadedError"):
        return f"{who} had a server problem, even after retries. Try again in a minute."
    if name == "ComputerUseError":
        return f"The computer-use step was refused: {msg[:200]}"
    return f"{name}: {msg[:300]}"


def screen_recording_allowed() -> bool:
    """Without Screen Recording permission macOS returns screenshots with only the wallpaper,
    and the model would click blindly. Checks without prompting."""
    try:
        import Quartz
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return True  # can't tell (older macOS): don't block


APP_SCREEN_PERMISSION_HELP = ("Screen Recording permission is missing for Saarthi, so screenshots would show only "
                              "the wallpaper. System Settings > Privacy & Security > Screen & System Audio Recording: "
                              "turn on Saarthi, then quit and reopen Saarthi.")


def screen_permission_help() -> str:
    return APP_SCREEN_PERMISSION_HELP if in_app() else SCREEN_PERMISSION_HELP


SCREEN_PERMISSION_HELP = ("Screen Recording permission is missing for the app running macpilot, so screenshots "
                          "would show only the wallpaper. System Settings > Privacy & Security > Screen & System "
                          "Audio Recording: turn on your terminal app (or Python), then restart that app.")
