"""Turn exceptions into one plain sentence with what to do about it.

API errors (bad key, unknown model, no credits, no internet) end the task with this message
instead of a traceback, and they never fall through to the screen route, which would hit the
same error and cost more."""

from __future__ import annotations

import os
import re

API_TIMEOUT = float(os.environ.get("SAARTHI_API_TIMEOUT", "90"))  # seconds per model call
API_RETRIES = 3  # the SDK retries connection errors, 408/409/429 and 5xx with backoff


def in_app() -> bool:
    """True when the engine runs inside the Saarthi menu-bar app (set by the app for its child process)."""
    return os.environ.get("SAARTHI_APP") == "1"


class FatalError(Exception):
    """An error that retrying or another route won't fix (e.g. a missing permission)."""


def is_api_error(e: BaseException) -> bool:
    mod = type(e).__module__ or ""
    return mod.startswith(("openai", "anthropic"))


def _provider(e: BaseException) -> tuple[str, str]:
    if (type(e).__module__ or "").startswith("anthropic"):
        return "Anthropic", "ANTHROPIC_API_KEY (or run `ant auth login`)"
    return "OpenAI", "OPENAI_API_KEY"


def _api_message(msg: str) -> str:
    """The provider's own sentence from an SDK error ("Error code: 429 - {'error': {'message': ...}}"),
    without organization, project or account ids, at most 220 characters."""
    m = re.search(r"""['"]message['"]\s*:\s*(['"])(.*?)\1\s*[,}]""", msg, re.S)
    text = m.group(2) if m else re.sub(r"^Error code: \d+ - ", "", msg)
    text = re.sub(r"\b(org|proj|user|acct)[-_][A-Za-z0-9]+", "<id>", text)
    text = re.sub(r"\s+in organization <id>", "", text)
    return " ".join(text.replace("\\'", "'").split())[:220]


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
        # "... on tokens per day (TPD): Limit 2000000, ... Please try again in 14m2.5s." (no org id shown)
        kind = re.search(r"\bon ((?:tokens|requests) per \w+)", msg)
        wait = re.search(r"try again in ([0-9][0-9hms.]*[hms])", msg)
        what = f" on {kind.group(1)}" if kind else ""
        model_part = f" for{m}" if m else ""
        if wait:
            return f"{who} rate limit{model_part}{what}. It resets in about {wait.group(1)}."
        says = _api_message(msg)
        if says and not kind:
            return f"{who} rate limit hit{model_part}. {who} says: {says}"
        return f"{who} rate limit hit{model_part}{what}, even after retries. Wait a minute and try again."
    if name == "BadRequestError":
        if "model" in low and ("support" in low or "not" in low):
            return f"The model{m} can't do this request ({msg[:160]}). Try another model."
        return f"{who} refused the request as invalid: {msg[:200]}"
    if name in ("APITimeoutError",):
        return f"{who} didn't answer within {API_TIMEOUT:.0f}s (after retries). Try again; set SAARTHI_API_TIMEOUT to wait longer."
    if name == "APIConnectionError":
        return f"Can't reach {who}. Check this Mac's internet connection (retried {API_RETRIES} times)."
    if name in ("InternalServerError", "ServiceUnavailableError", "OverloadedError"):
        return f"{who} had a server problem, even after retries. Try again in a minute."
    if name == "ComputerUseError":
        return f"The computer-use step was refused: {msg[:200]}"
    return f"{name}: {msg[:300]}"


# ---- Accessibility permission that is missing or stale ------------------------------------- #

APP_AX_PERMISSION_HELP = ("Saarthi lost Accessibility permission (it is missing or stale, e.g. after a rebuild). "
                          "Re-add it: System Settings > Privacy & Security > Accessibility, remove Saarthi with "
                          "the minus button, add it again, then reopen Saarthi.")
AX_PERMISSION_HELP = ("Accessibility permission is missing or stale for the app running saarthi. Re-add it: "
                      "System Settings > Privacy & Security > Accessibility, remove your terminal app (or VS "
                      "Code) with the minus button, add it again, then quit and reopen that app.")


def accessibility_help() -> str:
    return APP_AX_PERMISSION_HELP if in_app() else AX_PERMISSION_HELP


class AXPermissionError(FatalError):
    """macOS refuses accessibility calls (kAXErrorAPIDisabled), or every app stopped answering."""

    def __init__(self, detail: str = ""):
        super().__init__(accessibility_help())
        self.detail = detail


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


SCREEN_PERMISSION_HELP = ("Screen Recording permission is missing for the app running saarthi, so screenshots "
                          "would show only the wallpaper. System Settings > Privacy & Security > Screen & System "
                          "Audio Recording: turn on your terminal app (or Python), then restart that app.")


# ---- a task that didn't finish, in plain words with one thing to try ------------------------ #

def split_fix(text: str) -> tuple[str, str]:
    """friendly() messages end with what to do: 'Can't reach OpenAI. Check the internet.' ->
    ('Can't reach OpenAI.', 'Check the internet.'). One sentence: no fix in it."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z(])", (text or "").strip())
    if len(parts) > 1:
        return " ".join(parts[:-1]), parts[-1]
    return (text or "").strip(), ""


def explain(outcome: str, text: str) -> tuple[str, str]:
    """(problem, fix) for the end of a task; both empty when there is nothing to explain."""
    if outcome == "error":
        problem, fix = split_fix(text or "Something went wrong.")
        if not fix:
            fix = ("Try again. If it keeps happening, check the engine log (Settings > Engine)." if in_app()
                   else "Try again. If it keeps happening, check the run's actions.jsonl.")
        return problem, fix
    if outcome == "max_steps":
        where = ("raise the step limits in Settings > General > Tasks" if in_app()
                 else "raise it with --max-steps / --screen-steps (or SAARTHI_MAX_STEPS)")
        return "I hit the step limit before finishing.", f"To let tasks run longer, {where}."
    if outcome == "escalate":
        return ("This needs the screenshot route, which was off for this task.",
                "Unlock the Mac (or allow the screen route) and try again.")
    if outcome == "failed":
        return (f"A step failed: {text}" if text else "A step failed."), "Try again: the AI will plan it fresh."
    if outcome == "rejected":
        return "Stopped at your answer to an approval.", ""
    return "", ""
