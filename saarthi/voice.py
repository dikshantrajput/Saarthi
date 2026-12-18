"""Voice: speech-to-text for the Mac app and the phone, the spoken yes / no / stop words, and
the few short things Saarthi says out loud.

Transcription runs here, in the engine, for both front ends: the Mac app records a WAV and
sends its path over the bridge; the phone uploads its recording to `POST /api/voice`. The API
key never leaves the Mac. The Mac app can use Apple's on-device recognizer instead (free,
private); then it sends the text and only `handle_utterance` runs here.

Model: gpt-transcribe ($0.0045 per minute of audio, OpenAI pricing page, Dec 2026), with
languages ["en", "hi"] for English, Hindi and Hinglish, a prompt asking for Hinglish in Roman
letters, and `keywords` for names that must come out intact (people, files, apps).
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from saarthi.errors import FatalError

DEFAULT_MODEL = "gpt-transcribe"
# US dollars per minute of audio, from https://developers.openai.com/api/docs/pricing (checked Dec 2026).
PRICE_PER_MINUTE = {"gpt-transcribe": 0.0045, "gpt-4o-transcribe": 0.006, "gpt-4o-mini-transcribe": 0.003,
                    "whisper-1": 0.006}
LANGUAGES = ["en", "hi"]  # gpt-transcribe only: English, Hindi, and the two mixed (Hinglish)
PROMPT = ("A person giving a short command to their Mac assistant, in English, Hindi, or Hinglish (the two "
          "mixed). Write Hindi words in Roman letters, the way Hinglish is typed (\"Rahul ko report bhej do\"). "
          "Keep English words in English. Keep names of people, files, apps and websites exactly as said, "
          "e.g. report.pdf, WhatsApp, Google Chrome.")
MAX_KEYWORDS = 60
MAX_SECONDS = 60          # longer recordings are refused before any API call (cost guard)
AUDIO_TYPES = {           # upload Content-Type -> file extension the API accepts
    "audio/webm": "webm", "audio/mp4": "mp4", "audio/x-m4a": "m4a", "audio/m4a": "m4a", "audio/ogg": "ogg",
    "audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/mpeg": "mp3",
}


class VoiceError(FatalError):
    """A recording that can't be transcribed (too long, wrong format), in plain words."""


VOICE_REFUSED = "That step is marked risky, so it needs a click or a tap. Voice can't approve it."


@dataclass
class Transcript:
    text: str
    model: str
    seconds: float | None = None       # length of the audio, as measured by whoever recorded it
    cost_usd: float | None = None      # estimate: seconds x the published per-minute price
    languages: list[str] = field(default_factory=list)
    usage: dict | None = None          # what the API reported, kept for checking the estimate
    api_secs: float = 0.0              # how long the API call took


def model() -> str:
    return os.environ.get("SAARTHI_STT_MODEL") or DEFAULT_MODEL


def estimate_cost(seconds: float | None, model_name: str) -> float | None:
    price = PRICE_PER_MINUTE.get(model_name)
    if seconds is None or price is None:
        return None
    return round(seconds / 60 * price, 6)


# ---- names that must survive transcription ------------------------------------------------ #

def clean_keywords(words) -> list[str]:
    """The API rejects the whole request if a keyword contains <, > or a line break."""
    out: list[str] = []
    for w in words or ():
        w = re.sub(r"[<>\r\n]", " ", str(w))
        w = re.sub(r"\s+", " ", w).strip()[:60]
        if w and w.lower() not in {x.lower() for x in out}:
            out.append(w)
    return out[:MAX_KEYWORDS]


def running_app_names(limit: int = 30) -> list[str]:
    """Names of the apps open right now: the ones a spoken task most likely names."""
    try:
        from AppKit import NSApplicationActivationPolicyRegular, NSWorkspace
    except ImportError:
        return []
    apps = NSWorkspace.sharedWorkspace().runningApplications()
    names = [str(a.localizedName()) for a in apps
             if a.activationPolicy() == NSApplicationActivationPolicyRegular and a.localizedName()]
    return names[:limit]


def default_keywords() -> list[str]:
    """The person's own list (Settings > Voice in the app, or SAARTHI_VOICE_WORDS) first, then open apps."""
    own = [w for w in re.split(r"[,\n]", os.environ.get("SAARTHI_VOICE_WORDS", "")) if w.strip()]
    return clean_keywords(own + running_app_names())


# ---- speech to text ----------------------------------------------------------------------- #

def transcribe(data: bytes, filename: str, seconds: float | None = None, *, client=None,
               model_name: str | None = None, keywords: list[str] | None = None) -> Transcript:
    """One recording to text. Raises on API errors (errors.friendly() words them)."""
    if seconds is not None and seconds > MAX_SECONDS:
        raise VoiceError(f"That recording is {seconds:.0f} s long; the limit is {MAX_SECONDS} s.")
    m = model_name or model()
    if client is None:
        from openai import OpenAI

        from saarthi.errors import API_RETRIES, API_TIMEOUT
        client = OpenAI(timeout=API_TIMEOUT, max_retries=API_RETRIES)
    kw: dict = dict(model=m, file=(filename, data), prompt=PROMPT)
    if m == "gpt-transcribe":
        kw["languages"] = LANGUAGES
        words = clean_keywords(default_keywords() if keywords is None else keywords)
        if words:
            kw["keywords"] = words
    t0 = time.time()
    r = client.audio.transcriptions.create(**kw)
    usage = r.usage.model_dump() if getattr(r, "usage", None) is not None else None
    if usage and usage.get("type") == "duration" and usage.get("seconds"):
        seconds = float(usage["seconds"])  # what the API bills by, when it says
    langs = [getattr(x, "code", None) or (x.get("code") if isinstance(x, dict) else str(x))
             for x in (getattr(r, "languages", None) or [])]
    return Transcript(text=(r.text or "").strip(), model=m, seconds=seconds, cost_usd=estimate_cost(seconds, m),
                      languages=[x for x in langs if x], usage=usage, api_secs=round(time.time() - t0, 2))


def record_usage(runs_dir: Path, t: Transcript, source: str) -> None:
    """One line per transcription in runs/voice_usage.jsonl: what voice has cost so far."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": source,
           **{k: v for k, v in asdict(t).items() if k != "text"}, "chars": len(t.text)}
    with (runs_dir / "voice_usage.jsonl").open("a") as f:
        f.write(json.dumps(rec) + "\n")


# ---- what a short utterance means --------------------------------------------------------- #

YES = {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "allow", "allow it", "do it", "go ahead", "yes please",
       "haan", "han", "haa", "ha", "haanji", "haan ji", "ha ji", "ji", "ji haan", "theek hai", "thik hai",
       "kar do", "karo", "chalo", "haan kar do", "हाँ", "हां", "हा", "जी", "जी हाँ", "जी हां", "हाँ जी",
       "हां जी", "ठीक है", "कर दो", "हाँ कर दो"}
NO = {"no", "nope", "nah", "don't", "dont", "do not", "deny", "no thanks", "nahi", "nahin", "na", "mat",
      "mat karo", "rehne do", "nahi karna", "नहीं", "नही", "ना", "मत", "मत करो", "रहने दो"}
STOP = {"stop", "stop it", "stop the task", "stop that", "halt", "abort", "cancel", "ruko", "ruk jao", "bas",
        "bas karo", "band karo", "रुको", "रुक जाओ", "बस", "बस करो", "बंद करो"}
STOP_FIRST = {"stop", "halt", "abort", "ruko", "रुको"}  # "stop the music" while a task runs still stops it
# Transcripts spell Hindi words either way ("रूको" / "रुको", "हां" / "हाँ"): match on one spelling.
_DEVANAGARI_VARIANTS = str.maketrans({"ू": "ु", "ी": "ि", "ँ": "ं", "ऊ": "उ", "ई": "इ"})
_PUNCT = re.compile(r"[.,!?;:\"'“”‘’()\[\]\-–—।…]")
_FILLER = re.compile(r"^(hey |ok |okay )?(saarthi|sarthi|सारथी)\s+|\s+(please|plz)$|^please\s+")


def normalize(text: str) -> str:
    s = _PUNCT.sub(" ", (text or "").lower().translate(_DEVANAGARI_VARIANTS))
    s = re.sub(r"\s+", " ", s).strip()
    return _FILLER.sub("", s).strip()


_YES, _NO, _STOP = ({normalize(w) for w in ws} for ws in (YES, NO, STOP))
_STOP_FIRST = {normalize(w) for w in STOP_FIRST}


def command(text: str, running: bool) -> str:
    """'yes', 'no', 'stop' or '' (not a command: a task, or nothing). Only a whole, short
    utterance counts, so "notes kholo" is a task, not a "no"."""
    s = normalize(text)
    if s in _STOP or (running and s.split(" ", 1)[0] in _STOP_FIRST):
        return "stop"
    if s in _YES:
        return "yes"
    if s in _NO:
        return "no"
    return ""


def handle_utterance(runner, text: str) -> dict:
    """What a transcribed utterance does, the same for the Mac app and the phone.

    Returns {"action", "text", "detail", "spoken"}. action:
      task      nothing is running: the front end shows the text, then runs it unless cancelled
      stop      a task was running and is stopping
      answered  answered the open approval (safe confirms only)
      refused   a voice answer to a risky approval: it needs a click or tap
      ignored   nothing to do (e.g. "yes" with no question open, or talking while a task runs)
      empty     nothing was heard
    """
    text = (text or "").strip()
    if not normalize(text):
        return _r("empty", text, "I didn't catch that.")
    running = runner.running
    cmd = command(text, running)
    if cmd == "stop":
        if running and runner.stop():
            return _r("stop", text, "Stopping before the next step.", "Stopping.")
        return _r("ignored", text, "Nothing is running.")
    if cmd in ("yes", "no"):
        ask = runner.open_confirm()
        if ask is None:
            return _offer_answer(runner, text, cmd == "yes")
        err = runner.try_answer(ask["pending"], {"approved": cmd == "yes", "via": "voice"})
        if err:
            return _r("refused", text, err, err)
        if cmd == "yes":
            return _r("answered", text, "Allowed.", "Okay.")
        return _r("answered", text, "Not allowed. The task stops.", "Okay, I won't. Stopping the task.")
    if running:
        return _r("ignored", text, "A task is running. Say “stop” to stop it.")
    return _r("task", text, "")


def _offer_answer(runner, text: str, yes: bool) -> dict:
    """ "yes" or "no" with no approval open: the answer to the follow-up offer just made ("Want
    me to open his latest game?"). A yes becomes the offered task, as if the person had said it:
    the front end shows it, then runs it like any other, with the usual approvals. Nothing runs
    that wasn't offered and accepted."""
    offer = runner.pending_offer() if hasattr(runner, "pending_offer") else None
    if offer is None:
        return _r("ignored", text, "There's no question to answer.")
    runner.offer = None  # answered: a second "yes" does nothing
    if getattr(runner, "conversation", None) is not None:
        runner.conversation.drop_offer()
    if not yes:
        return _r("ignored", text, "Okay, not that.", "Okay.")
    if not offer.get("task"):  # "What's next?": a yes says nothing about what
        return _r("ignored", text, "Say what you'd like next.", "Sure, what next?")
    return _r("task", offer["task"], f"Accepted: {offer['text']}")


def _r(action: str, text: str, detail: str, spoken: str = "") -> dict:
    return {"action": action, "text": text, "detail": detail, "spoken": spoken}


# ---- the few things said out loud --------------------------------------------------------- #

def first_sentence(text: str, limit: int = 160) -> str:
    s = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"(.+?[.!?])(\s|$)", s)
    s = m.group(1) if m else s
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


_BULLET = re.compile(r"^\s*(?:[-*•+]|\d{1,2}[.)])\s+")


def plain_text(markdown: str) -> str:
    """Markdown as it should sound: no **, `, # or link targets."""
    s = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", markdown or "")   # [text](url) -> text
    s = re.sub(r"`{1,3}([^`]*)`{1,3}", r"\1", s)
    s = re.sub(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", s)
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s, flags=re.M)
    s = re.sub(r"^\s*>\s?", "", s, flags=re.M)
    return s


def spoken_answer(answer: str, max_items: int = 3, item_chars: int = 140, text_chars: int = 300) -> str:
    """An answer read aloud: an intro line and up to max_items list items, or the first few
    sentences of a paragraph; then "The rest is on screen." when anything was left out."""
    lines = [ln for ln in (answer or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    items = [i for i, ln in enumerate(lines) if _BULLET.match(ln)]
    left_out = False

    def clean(s: str) -> str:
        return re.sub(r"\s+", " ", plain_text(_BULLET.sub("", s))).strip()

    if items:
        intro = [clean(ln) for ln in lines[: items[0]]][:1]
        said = []
        for i in items[:max_items]:
            item = clean(lines[i])
            short = item if len(item) <= item_chars else first_sentence(item, item_chars)
            left_out |= short != item
            said.append(short.rstrip(".") + ".")
        last_said = items[:max_items][-1]
        left_out |= len(items) > max_items or len(lines) > last_said + 1 or items[0] > 1  # more items, or other lines
        parts = intro + said
    else:
        text = clean(" ".join(lines))
        parts, size = [], 0
        for sent in re.split(r"(?<=[.!?])\s+", text):
            if parts and size + len(sent) > text_chars:
                left_out = True
                break
            parts.append(sent if len(sent) <= text_chars else first_sentence(sent, text_chars))
            left_out |= len(sent) > text_chars
            size += len(sent) + 1
    out = " ".join(p.strip() for p in parts if p.strip())
    return f"{out} The rest is on screen." if left_out else out


def spoken_confirm(intent: str, risk: str) -> str:
    """An approval question, read out. Risky ones say they need a click: voice can't answer them."""
    if risk:
        return f"{intent} This one needs a click or tap."
    return f"{intent} Say yes or no."


# Words about how a task was done, not what it got: never said unless the person used them too.
MECHANICS = re.compile(
    r"\b(?:google\s+chrome|chrome|safari|firefox|arc|brave|edge|browser|tab|window|url|link|https?|www|"
    r"menu|button|click(?:ed|ing)?|press(?:ed|ing)?|typed|scroll(?:ed|ing)?|applescript|shell|terminal|command|"
    r"screenshot|finder|system\s+settings|system\s+preferences|gmail|google\s+calendar|google|youtube|"
    r"spotify|apple\s+music|notes\s+app|mail\s+app)\b|\w+\.(?:com|org|net|in|io)\b", re.I)


def mentions_mechanics(text: str, task: str = "", names=()) -> bool:
    """Does a line name an app, site, URL or click that the person didn't name themselves?
    names: apps and sites the task worked in (Gmail, Notes...), checked the same way."""
    asked = (task or "").lower()
    low = (text or "").lower()
    for m in MECHANICS.finditer(low):
        if m.group(0) not in asked:
            return True
    for n in names or ():
        n = (n or "").strip().lower()
        if len(n) > 2 and re.search(r"\b" + re.escape(n) + r"\b", low) and n not in asked:
            return True
    return False


def spoken_end(summary: dict, task: str = "", names=()) -> str:
    """The result of a task in one sentence, about what the person wanted. Never the log, and
    never the app, site or click it took (unless they named it): a summary that does falls back
    to "Done." (the screen shows the full one)."""
    outcome = summary.get("outcome") or ""
    text = first_sentence(summary.get("final_text") or "")
    route = summary.get("route") or ""
    if outcome == "finished":
        if summary.get("say"):  # a rule's own line ("Here's Magnus Carlsen.")
            return summary["say"]
        if route in ("recipe", "rules") or not text:
            return "Done."
        if mentions_mechanics(text, task or summary.get("task") or "", names):
            return "Done."
        return text
    if outcome in ("stopped", "aborted"):
        return "Stopped."
    if outcome == "rejected":
        return "Okay, I stopped there."
    if outcome == "dry-run":
        return "Dry run done. Nothing was changed."
    if outcome == "error":
        return f"That didn't work. {text}" if text else "That didn't work."
    if outcome == "max_steps":
        return "I hit the step limit before finishing. You can raise it in Settings."
    if outcome:
        return "That didn't finish."
    return ""
