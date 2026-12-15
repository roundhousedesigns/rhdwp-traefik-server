"""Session cookies for the single dashboard operator."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def same(left: str, right: str) -> bool:
    """Compare strings without leaking the length in the timing of compare_digest."""
    return hmac.compare_digest(_digest(left), _digest(right))


def cookie_value(header: str | None, name: str) -> str:
    """Return one cookie value from a Cookie header."""
    if not header:
        return ""
    for part in header.split(";"):
        if "=" not in part:
            continue
        key, value = part.strip().split("=", 1)
        if key == name:
            return value
    return ""


class Auth:
    """One username and password, held in memory for the process lifetime."""

    def __init__(self, user: str, password: str) -> None:
        if not user or not password:
            raise RuntimeError("Dashboard credentials are required")
        self.user = user
        self.password = password
        self._lock = threading.Lock()
        self._sessions: dict[str, dict] = {}
        self._fails: dict[str, list[float]] = {}

    def login(self, user: str, password: str, client: str) -> dict | str | None:
        """Return a session, 'locked', or None when the password is wrong."""
        with self._lock:
            if self._limited(client):
                return "locked"
            ok = same(user or "", self.user) and same(password or "", self.password)
            if not ok:
                self._fails.setdefault(client, []).append(time.time())
                return None
            self._fails.pop(client, None)
            token = secrets.token_urlsafe(32)
            csrf = secrets.token_urlsafe(32)
            self._sessions[token] = {
                "user": self.user,
                "csrf": csrf,
                "expires": time.time() + 12 * 60 * 60,
            }
            self._prune()
            return {"token": token, "csrf": csrf, "user": self.user}

    def session(self, token: str) -> dict | None:
        """Return a live session, or None."""
        if not token:
            return None
        with self._lock:
            row = self._sessions.get(token)
            if not row:
                return None
            if row["expires"] < time.time():
                self._sessions.pop(token, None)
                return None
            return {"user": row["user"], "csrf": row["csrf"]}

    def logout(self, token: str) -> None:
        """Drop one session."""
        with self._lock:
            self._sessions.pop(token, None)

    def csrf_ok(self, token: str, header: str) -> bool:
        """Return True when the header matches the session token."""
        row = self.session(token)
        if not row or not header:
            return False
        return hmac.compare_digest(row["csrf"], header)

    def _limited(self, client: str) -> bool:
        now = time.time()
        recent = [stamp for stamp in self._fails.get(client, []) if now - stamp < 900]
        self._fails[client] = recent
        return len(recent) >= 8

    def _prune(self) -> None:
        now = time.time()
        expired = [token for token, row in self._sessions.items() if row["expires"] < now]
        for token in expired:
            self._sessions.pop(token, None)
        overflow = len(self._sessions) - 50
        if overflow <= 0:
            return
        ordered = sorted(self._sessions.items(), key=lambda item: item[1]["expires"])
        for token, _row in ordered[:overflow]:
            self._sessions.pop(token, None)


def session_cookie(token: str, secure: bool, clear: bool = False) -> str:
    """Build the Set-Cookie header. Secure is set on the public HTTPS host."""
    if clear:
        value = "fleet_session="
        age = "0"
    else:
        value = f"fleet_session={token}"
        age = "43200"
    parts = [
        value,
        "HttpOnly",
        "SameSite=Strict",
        "Path=/",
        f"Max-Age={age}",
    ]
    if secure:
        parts.append("Secure")
    return "; ".join(parts)
