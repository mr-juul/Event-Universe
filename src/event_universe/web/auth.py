"""Local authentication: PBKDF2 password hashes, server-side sessions with per-session CSRF tokens, login throttling."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from .. import audit
from ..db import iso, transaction, utc_now

ROLES = ("viewer", "editor", "admin")
ITERATIONS = 390_000
SESSION_IDLE = timedelta(hours=8)
SESSION_MAX = timedelta(days=7)
MAX_FAILURES = 5
FAILURE_WINDOW = timedelta(minutes=15)


class AuthError(ValueError):
    pass


def hash_password(password: str, *, iterations: int = ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt, digest = stored.split("$")
    except ValueError:
        return False
    if scheme != "pbkdf2_sha256":
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(candidate.hex(), digest)


def check_password_policy(password: str, username: str) -> None:
    if len(password) < 12:
        raise AuthError("passwords need at least 12 characters")
    if password.lower() == username.lower() or len(set(password)) < 6:
        raise AuthError("password is too simple")


def has_role(user_role: str, required: str) -> bool:
    return ROLES.index(user_role) >= ROLES.index(required)


@dataclass(frozen=True)
class User:
    user_id: str
    username: str
    display_name: str
    role: str


@dataclass(frozen=True)
class Session:
    user: User
    csrf_token: str
    expires_at: str


_DUMMY: list[str] = []


def _dummy_hash() -> str:
    # A fixed dummy hash keeps login timing similar for unknown usernames.
    if not _DUMMY:
        _DUMMY.append(hash_password("not-a-real-password"))
    return _DUMMY[0]


class Auth:
    def __init__(self, conn: sqlite3.Connection, clock=utc_now):
        self.conn = conn
        self.clock = clock

    # -- users ---------------------------------------------------------------------------------------
    def add_user(self, username: str, password: str, *, role: str, display_name: str = "", actor: str) -> User:
        username = username.strip().lower()
        if not username or len(username) > 40 or not username.replace("-", "").replace(".", "").replace("_", "").isalnum():
            raise AuthError("usernames use letters, digits, '.', '-' or '_' (max 40)")
        if role not in ROLES:
            raise AuthError(f"role must be one of {ROLES}")
        check_password_policy(password, username)
        now_s = iso(self.clock())
        user_id = str(uuid.uuid4())
        with transaction(self.conn):
            if self.conn.execute("SELECT 1 FROM web_users WHERE username = ?", (username,)).fetchone():
                raise AuthError("username already exists")
            self.conn.execute("INSERT INTO web_users(user_id, username, display_name, password_hash, role, created_at, "
                              "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (user_id, username, display_name.strip()[:80] or username, hash_password(password), role,
                               now_s, now_s))
            audit.record(self.conn, actor, "user.created", "user", username, {"role": role})
        return User(user_id, username, display_name or username, role)

    def set_password(self, username: str, password: str, *, actor: str) -> None:
        check_password_policy(password, username)
        with transaction(self.conn):
            changed = self.conn.execute("UPDATE web_users SET password_hash = ?, updated_at = ? WHERE username = ?",
                                        (hash_password(password), iso(self.clock()), username.lower())).rowcount
            if not changed:
                raise AuthError("unknown user")
            self.conn.execute("DELETE FROM web_sessions WHERE user_id = (SELECT user_id FROM web_users WHERE "
                              "username = ?)", (username.lower(),))
            audit.record(self.conn, actor, "user.password_changed", "user", username.lower(), {})

    def set_disabled(self, username: str, disabled: bool, *, actor: str) -> None:
        with transaction(self.conn):
            changed = self.conn.execute("UPDATE web_users SET disabled = ?, updated_at = ? WHERE username = ?",
                                        (int(disabled), iso(self.clock()), username.lower())).rowcount
            if not changed:
                raise AuthError("unknown user")
            if disabled:
                self.conn.execute("DELETE FROM web_sessions WHERE user_id = (SELECT user_id FROM web_users WHERE "
                                  "username = ?)", (username.lower(),))
            audit.record(self.conn, actor, "user.disabled" if disabled else "user.enabled", "user", username.lower(), {})

    def users(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT username, display_name, role, disabled, created_at, last_login_at FROM web_users ORDER BY username")]

    # -- login ---------------------------------------------------------------------------------------
    def throttled(self, username: str, remote_addr: str) -> bool:
        since = iso(self.clock() - FAILURE_WINDOW)
        failures = self.conn.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE success = 0 AND attempted_at >= ? AND (username = ? OR "
            "remote_addr = ?)", (since, username.lower(), remote_addr)).fetchone()[0]
        return failures >= MAX_FAILURES

    def login(self, username: str, password: str, remote_addr: str) -> tuple[str, Session]:
        username = username.strip().lower()[:40]
        if self.throttled(username, remote_addr):
            raise AuthError("too many failed attempts; wait 15 minutes")
        row = self.conn.execute("SELECT * FROM web_users WHERE username = ?", (username,)).fetchone()
        ok = verify_password(password, row["password_hash"] if row else _dummy_hash()) and row is not None \
            and not row["disabled"]
        now = self.clock()
        with transaction(self.conn):
            self.conn.execute("INSERT INTO login_attempts(username, remote_addr, success, attempted_at) "
                              "VALUES (?, ?, ?, ?)", (username, remote_addr, int(ok), iso(now)))
            if not ok:
                audit.record(self.conn, f"web:{remote_addr}", "user.login_failed", "user", username, {})
        if not ok:
            raise AuthError("invalid username or password")
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        expires = iso(now + SESSION_IDLE)
        with transaction(self.conn):
            self.conn.execute("DELETE FROM web_sessions WHERE expires_at < ?", (iso(now),))
            self.conn.execute("INSERT INTO web_sessions(session_hash, user_id, csrf_token, created_at, last_seen_at, "
                              "expires_at, remote_addr) VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (_digest(token), row["user_id"], csrf, iso(now), iso(now), expires, remote_addr))
            self.conn.execute("UPDATE web_users SET last_login_at = ? WHERE user_id = ?", (iso(now), row["user_id"]))
            audit.record(self.conn, f"user:{username}", "user.login", "user", username, {})
        return token, Session(User(row["user_id"], row["username"], row["display_name"], row["role"]), csrf, expires)

    def session(self, token: str | None) -> Session | None:
        if not token or len(token) > 100:
            return None
        now = self.clock()
        row = self.conn.execute(
            "SELECT s.*, u.username, u.display_name, u.role, u.disabled FROM web_sessions s JOIN web_users u "
            "ON u.user_id = s.user_id WHERE s.session_hash = ?", (_digest(token),)).fetchone()
        if row is None or row["disabled"] or row["expires_at"] < iso(now) or \
                row["created_at"] < iso(now - SESSION_MAX):
            return None
        expires = iso(now + SESSION_IDLE)
        if row["last_seen_at"] < iso(now - timedelta(minutes=1)):
            with transaction(self.conn):
                self.conn.execute("UPDATE web_sessions SET last_seen_at = ?, expires_at = ? WHERE session_hash = ?",
                                  (iso(now), expires, row["session_hash"]))
        return Session(User(row["user_id"], row["username"], row["display_name"], row["role"]), row["csrf_token"],
                       expires)

    def logout(self, token: str | None) -> None:
        if token:
            with transaction(self.conn):
                self.conn.execute("DELETE FROM web_sessions WHERE session_hash = ?", (_digest(token),))


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def csrf_ok(session: Session | None, submitted: str) -> bool:
    return bool(session and submitted) and hmac.compare_digest(session.csrf_token, submitted)
