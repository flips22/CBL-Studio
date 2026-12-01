"""The optional single password for the app (when it's opened to other devices).

Nothing here touches the web framework, so it can be tested on its own: which
addresses count as "this computer only", the session key, the value a signed-in
browser keeps, and the slow-down after wrong passwords.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_local(host: str) -> bool:
    """True when the app only listens on this computer."""
    return host.strip().lower().strip("[]") in LOCAL_HOSTS or host.startswith("127.")


def session_secret(path: Path) -> str:
    """A random key, made once and kept next to learned.db, that signs the login cookie."""
    try:
        text = path.read_text(encoding="utf-8").strip()
        if len(text) >= 32:
            return text
    except OSError:
        pass
    text = secrets.token_hex(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return text


def login_token(password: str, secret: str) -> str:
    """What a signed-in browser keeps. It changes when the password does, so changing
    the password signs everyone out."""
    return hmac.new(secret.encode(), b"cblstudio-login:" + password.encode(), hashlib.sha256).hexdigest()


def password_ok(given: str, password: str) -> bool:
    return hmac.compare_digest(given.encode(), password.encode())


class Throttle:
    """Slows down guessing: after a few wrong passwords from one address, each further
    try has to wait longer (up to max_wait seconds). A right password clears it."""

    def __init__(self, free: int = 3, max_wait: float = 60.0, forget_after: float = 900.0,
                 clock=time.monotonic):
        self.free, self.max_wait, self.forget_after, self.clock = free, max_wait, forget_after, clock
        self._fails: dict[str, tuple[int, float]] = {}  # address -> (wrong tries, when the last was)

    def wait(self, key: str) -> float:
        """Seconds before this address may try again (0 = now)."""
        fails, last = self._fails.get(key, (0, 0.0))
        now = self.clock()
        if fails and now - last > self.forget_after:
            del self._fails[key]
            return 0.0
        if fails < self.free:
            return 0.0
        delay = min(2.0 ** (fails - self.free), self.max_wait)
        return max(0.0, last + delay - now)

    def failed(self, key: str) -> None:
        fails, _ = self._fails.get(key, (0, 0.0))
        self._fails[key] = (fails + 1, self.clock())

    def succeeded(self, key: str) -> None:
        self._fails.pop(key, None)


def refuse_reason(host: str, password: str, allow_open: bool) -> str:
    """Why the app won't start ("" = fine): open to the network with no password."""
    if is_local(host) or password or allow_open:
        return ""
    return (f"CBL Studio would listen on {host} (other devices can reach it) without a password, so "
            "anyone on your network could add series to Mylar and share lists as you.\n"
            "Set a password with CBLSTUDIO_PASSWORD or [gui] password in cblstudio.toml.\n"
            "To open it without one anyway, use --no-password (or CBLSTUDIO_NO_PASSWORD=1).")
