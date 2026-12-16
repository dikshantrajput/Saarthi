"""Long-term memory: short facts the person asked Saarthi to keep ("remember that Rahul is
rahul@example.com", "remember I use the Primary inbox").

Explicit only. Nothing is ever saved on its own: every fact comes from the person saying
"remember ...", typing it in Settings, or adding it on the phone. Passwords, codes and card
numbers are refused, with the reason.

Stored as JSON in the Saarthi config dir (SAARTHI_CONFIG_DIR, default ~/.config/saarthi), file
mode 600, on this Mac only. Facts that relate to a task go into the planner's input (all of them
while there are fewer than ALL_BELOW).

Commands (handled in pipeline.run_task with no model call):
  remember (that) <fact>             save one
  what do you remember?              list them
  forget (that) <words>              remove the one that best matches
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

MAX_FACTS = 200
FACT_CHARS = 300
ALL_BELOW = 30          # with fewer facts than this, all go to the planner
RELEVANT_MAX = 12

SECRET_REFUSAL = ("I won't remember passwords, codes or card numbers: they would sit in a file on this Mac. "
                  "A password manager is the safe place for those.")

_REMEMBER = re.compile(r"^(?:please\s+)?(?:remember|keep\s+in\s+mind|note\s+down|make\s+a\s+note|yaad\s+rakh(?:na|o)?)"
                       r"(?:\s+(?:that|this|ki))?[\s,:]+(?P<fact>.+)$", re.I)
_NOT_A_FACT = re.compile(r"^(?:to|me\s+to)\b", re.I)   # "remember to call mom": a reminder, not a fact
_LIST = re.compile(r"^(?:what\s+(?:do|did)\s+you\s+(?:remember|know\s+about\s+me)|what\s+have\s+you\s+remembered|"
                   r"(?:list|show)(?:\s+me)?\s+(?:my\s+|your\s+|the\s+)?(?:memories|memory|remembered\s+facts|"
                   r"what\s+you\s+remember)|what(?:'s|\s+is)\s+in\s+your\s+memory)$", re.I)
_FORGET = re.compile(r"^(?:please\s+)?(?:forget|stop\s+remembering|delete\s+the\s+memory)(?:\s+(?:that|about))?\s+(?P<what>.+)$",
                     re.I)
_FORGET_ALL = re.compile(r"^(?:forget\s+everything\s+you\s+remember|forget\s+all\s+(?:my\s+)?(?:memories|facts)|"
                         r"clear\s+(?:all\s+)?(?:my\s+|your\s+)?(?:memories|memory))$", re.I)

_SECRET_WORDS = re.compile(
    r"\b(?:pass\s*words?|passcodes?|pass\s*phrases?|pins?|otps?|one[\s-]time\s+(?:code|password)|cvv|cvc|"
    r"security\s+codes?|verification\s+codes?|2fa|mfa|totp|recovery\s+(?:codes?|key|phrase)|seed\s+phrase|"
    r"api\s+keys?|secret\s+keys?|private\s+keys?|access\s+tokens?|tokens?|credit\s+cards?|debit\s+cards?|"
    r"card\s+numbers?|account\s+numbers?|routing\s+numbers?|iban|ssn|social\s+security|aadhaar|pan\s+number|"
    r"login|credentials?)\b", re.I)
_DIGITS = re.compile(r"\d(?:[ -]?\d){12,18}")      # 13 to 19 digits: maybe a card number
_KEYLIKE = re.compile(r"\b(?:sk|pk|ghp|xox[abp]|AKIA)[-_A-Za-z0-9]{12,}\b|\b[A-Za-z0-9_\-]{32,}\b")
_CODE_NEAR = re.compile(r"\bcode\b.*\b\d{4,8}\b|\b\d{4,8}\b.*\bcode\b", re.I)

_STOP = {"the", "a", "an", "is", "are", "was", "my", "i", "me", "to", "of", "and", "that", "this", "in", "on", "at",
         "for", "it", "be", "with", "use", "about", "what", "his", "her", "their", "from", "as", "do", "you"}


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _card_number(text: str) -> bool:
    """A 13-19 digit run that passes the card checksum. A phone number (+91 98765 43210) doesn't."""
    for m in _DIGITS.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return True
    return False


def is_secret(text: str) -> bool:
    t = text or ""
    return bool(_SECRET_WORDS.search(t) or _card_number(t) or _KEYLIKE.search(t) or _CODE_NEAR.search(t))


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[\w@.+-]+", (text or "").lower()) if w not in _STOP and len(w) > 1}


def parse(task: str) -> tuple[str, str] | None:
    """('remember', fact) | ('list', '') | ('forget', words) | ('forget_all', '') | None."""
    from saarthi.rules import clean_command
    t = clean_command(task).rstrip(".!").strip()
    if _LIST.match(t.rstrip("?")):
        return ("list", "")
    if _FORGET_ALL.match(t):
        return ("forget_all", "")
    m = _REMEMBER.match(t)
    if m and not _NOT_A_FACT.match(m["fact"]):
        return ("remember", m["fact"].strip().rstrip("?").strip())
    m = _FORGET.match(t)
    if m:
        return ("forget", m["what"].strip())
    return None


class Memory:
    """The remembered facts: [{"id", "text", "ts"}], oldest first."""

    def __init__(self, path: Path | None = None, on_change=None):
        if path is None:
            from saarthi.remote.auth import config_dir
            path = config_dir() / "memory.json"
        self.path = Path(path)
        self.on_change = on_change   # (facts) -> None: the event bus
        self._lock = threading.Lock()
        self._facts: list[dict] = []
        try:
            data = json.loads(self.path.read_text())
            if isinstance(data, list):
                self._facts = [f for f in data if isinstance(f, dict) and isinstance(f.get("text"), str)]
        except (OSError, ValueError):
            pass

    # ---- reading ---- #

    def facts(self) -> list[dict]:
        with self._lock:
            return [dict(f) for f in self._facts]

    def relevant(self, task: str) -> list[str]:
        """Facts that relate to the task: all of them while the list is short, otherwise the ones
        sharing a word with it (best first)."""
        facts = self.facts()
        if len(facts) < ALL_BELOW:
            return [f["text"] for f in facts]
        want = _words(task)
        scored = sorted(((len(want & _words(f["text"])), i, f["text"]) for i, f in enumerate(facts)), reverse=True)
        return [text for score, _, text in scored if score > 0][:RELEVANT_MAX]

    def block(self, task: str) -> str:
        rel = self.relevant(task)
        if not rel:
            return ""
        return ("Things the person asked you to remember (use them when they apply; \"I\" is the person):\n"
                + "\n".join(f"- {t}" for t in rel))

    # ---- changing (each one saves) ---- #

    def add(self, text: str) -> tuple[bool, str]:
        """(saved, message). Refuses secrets, empty text and duplicates."""
        text = " ".join((text or "").split())[:FACT_CHARS]
        if not text:
            return False, "There's nothing to remember."
        if is_secret(text):
            return False, SECRET_REFUSAL
        with self._lock:
            if any(f["text"].lower() == text.lower() for f in self._facts):
                return False, "I already remember that."
            if len(self._facts) >= MAX_FACTS:
                return False, f"I can keep {MAX_FACTS} facts; forget some first (Settings > Memory)."
            self._facts.append({"id": secrets.token_hex(4), "text": text, "ts": round(time.time())})
            self._save_locked()
        self._changed()
        return True, f"Got it. I'll remember: {text}"

    def remove(self, fact_id: str) -> bool:
        with self._lock:
            before = len(self._facts)
            self._facts = [f for f in self._facts if f["id"] != fact_id]
            gone = len(self._facts) != before
            if gone:
                self._save_locked()
        if gone:
            self._changed()
        return gone

    def edit(self, fact_id: str, text: str) -> tuple[bool, str]:
        text = " ".join((text or "").split())[:FACT_CHARS]
        if not text:
            return (self.remove(fact_id), "Removed.")
        if is_secret(text):
            return False, SECRET_REFUSAL
        with self._lock:
            for f in self._facts:
                if f["id"] == fact_id:
                    f["text"] = text
                    self._save_locked()
                    break
            else:
                return False, "That fact is gone."
        self._changed()
        return True, "Saved."

    def forget(self, words: str) -> dict | None:
        """Removes the one fact that best matches the words; returns it, or None."""
        want = _words(words)
        with self._lock:
            best, score = None, 0
            for f in self._facts:
                s = len(want & _words(f["text"]))
                if s > score:
                    best, score = f, s
            if best is None:
                return None
            self._facts.remove(best)
            self._save_locked()
        self._changed()
        return best

    def clear(self) -> int:
        with self._lock:
            n = len(self._facts)
            self._facts = []
            self._save_locked()
        self._changed()
        return n

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self._facts, f, indent=1, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def _changed(self) -> None:
        if self.on_change:
            try:
                self.on_change(self.facts())
            except Exception:
                pass


def handle(task: str, memory: Memory) -> dict | None:
    """A memory command as a finished summary (no model call), or None when it isn't one."""
    cmd = parse(task)
    if cmd is None:
        return None
    kind, arg = cmd
    answer = ""
    if kind == "remember":
        ok, msg = memory.add(arg)
        # a refusal (a secret, a duplicate) is an answer, not a failure: nothing went wrong
        outcome, say = "finished", ("Got it, I'll remember that." if ok else msg)
    elif kind == "list":
        facts = memory.facts()
        outcome = "finished"
        if facts:
            msg = f"I remember {len(facts)} thing{'s' if len(facts) != 1 else ''}."
            answer = "\n".join(f"- {f['text']}" for f in facts)
        else:
            msg = "I don't remember anything yet. Say \"remember that ...\" to add something."
        say = msg
    elif kind == "forget_all":
        n = memory.clear()
        outcome, msg = "finished", (f"Forgot all {n} things I remembered." if n else "There was nothing to forget.")
        say = msg
    else:
        gone = memory.forget(arg)
        outcome = "finished"
        msg = f"Forgot: {gone['text']}" if gone else "I don't have anything like that remembered."
        say = "Okay, forgotten." if gone else msg
    return dict(route="memory", outcome=outcome, final_text=msg, answer=answer, say=say)
