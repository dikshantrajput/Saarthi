"""Pairing and sessions for the phone.

- `saarthi serve` prints a pairing link with a one-time code (10 minutes, single use).
- Opening it gives that browser a long random session token in an HttpOnly cookie.
- Only a SHA-256 hash of each token is stored (~/.config/saarthi/remote_sessions.json, mode 600),
  so the file alone can't be used to log in. Sessions unused for 30 days expire.
- `saarthi serve --revoke-all` logs every device out.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

PAIR_TTL = 600
SESSION_IDLE_TTL = 30 * 24 * 3600
COOKIE = "mp_session"


def config_dir() -> Path:
    return Path(os.environ.get("SAARTHI_CONFIG_DIR", Path.home() / ".config" / "saarthi"))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / "remote_sessions.json"
        self._lock = threading.Lock()
        self._pair: tuple[str, float] | None = None
        try:
            self.sessions: dict[str, dict] = json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            self.sessions = {}

    # ---- pairing ---------------------------------------------------------- #

    def new_pairing_code(self) -> str:
        code = secrets.token_urlsafe(18)
        with self._lock:
            self._pair = (code, time.time() + PAIR_TTL)
        return code

    def redeem(self, code: str, device: str, user: str | None, mode: str = "local") -> str | None:
        """Exchange a pairing code for a session token (once)."""
        with self._lock:
            if not self._pair or time.time() > self._pair[1] or not hmac.compare_digest(code, self._pair[0]):
                return None
            self._pair = None  # single use
            token = secrets.token_urlsafe(32)
            now = time.time()
            self.sessions[_hash(token)] = dict(created=now, last_seen=now, device=device[:120], user=user, mode=mode)
            self._save()
        return token

    # ---- sessions --------------------------------------------------------- #

    def check(self, token: str | None) -> dict | None:
        if not token:
            return None
        h = _hash(token)
        with self._lock:
            s = self.sessions.get(h)
            if s is None:
                return None
            now = time.time()
            if now - s["last_seen"] > SESSION_IDLE_TTL:
                del self.sessions[h]
                self._save()
                return None
            if now - s["last_seen"] > 3600:  # don't write the file on every request
                s["last_seen"] = now
                self._save()
            return {**s, "id": h[:8]}

    def set_prefs(self, token: str | None, **prefs) -> bool:
        """Remember something for this paired phone only (its mode, whether it saw the Screen control
        card). Kept with the session, so a phone that pairs again starts fresh."""
        if not token:
            return False
        with self._lock:
            s = self.sessions.get(_hash(token))
            if s is None:
                return False
            s.update(prefs)
            self._save()
        return True

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            if self.sessions.pop(_hash(token), None) is not None:
                self._save()

    def revoke_all(self) -> int:
        with self._lock:
            n = len(self.sessions)
            self.sessions = {}
            self._save()
        return n

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.sessions, indent=2))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)
