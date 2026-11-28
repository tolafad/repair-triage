"""Per-user sign-in and roles (F5). SQLite locally; DynamoDB with the deployment.

- Passwords are stored only as salted scrypt hashes (werkzeug).
- Wrong password and unknown username give the same message, and an unknown username
  is still checked against a dummy hash so it takes about as long.
- 5 failures in a row lock the account for 15 minutes; a success resets the count.
- Roles: officer (triage, queue, decisions, assistant, view documents) and editor
  (also changes documents). Cognito would be the production answer (limitation).
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from werkzeug.security import check_password_hash, generate_password_hash

ROLES = ("officer", "editor")
MIN_PASSWORD = 12
MAX_FAILS = 5
LOCK_MINUTES = 15
_USERNAME = re.compile(r"^[a-z][a-z0-9._-]{1,31}$")
DUMMY_HASH = generate_password_hash("not-a-real-password-used-for-timing")
WRONG = "Wrong username or password."


class UserError(ValueError):
    """A user can't be added or changed as asked (the message says why)."""


class SignInFailed(Exception):
    """Shown to the person signing in."""


@dataclass(frozen=True)
class User:
    username: str
    display_name: str
    role: str
    disabled: bool = False


def check_password_rules(username: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise UserError(f"Passwords must be at least {MIN_PASSWORD} characters.")
    if username.lower() in password.lower():
        raise UserError("The password must not contain the username.")


class UserStore:
    def __init__(self, path: Path | str, clock: Callable[[], datetime] | None = None):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.conn.execute("""CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY, display_name TEXT NOT NULL, role TEXT NOT NULL,
            password_hash TEXT NOT NULL, failed INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT, disabled INTEGER NOT NULL DEFAULT 0)""")
        self.conn.commit()

    @staticmethod
    def _norm(username: str) -> str:
        return username.strip().lower()

    def _row(self, username: str):
        return self.conn.execute(
            "SELECT username, display_name, role, password_hash, failed, locked_until, disabled "
            "FROM users WHERE username = ?", (self._norm(username),)).fetchone()

    def get(self, username: str) -> User | None:
        row = self._row(username)
        return User(row[0], row[1], row[2], bool(row[6])) if row else None

    def list(self) -> list[User]:
        rows = self.conn.execute("SELECT username, display_name, role, disabled FROM users ORDER BY username")
        return [User(r[0], r[1], r[2], bool(r[3])) for r in rows]

    def add(self, username: str, display_name: str, role: str, password: str) -> User:
        username = self._norm(username)
        if not _USERNAME.match(username):
            raise UserError("Usernames are 2 to 32 characters: lower-case letters, digits, '.', '_' or '-'.")
        if role not in ROLES:
            raise UserError(f"Role must be one of {ROLES}.")
        if self.get(username):
            raise UserError(f"User '{username}' already exists.")
        check_password_rules(username, password)
        with self.conn:
            self.conn.execute("INSERT INTO users (username, display_name, role, password_hash) VALUES (?, ?, ?, ?)",
                              (username, display_name.strip() or username, role, generate_password_hash(password)))
        return self.get(username)

    def _require(self, username: str) -> str:
        if not self.get(username):
            raise UserError(f"No user '{self._norm(username)}'.")
        return self._norm(username)

    def set_password(self, username: str, password: str) -> None:
        username = self._require(username)
        check_password_rules(username, password)
        with self.conn:
            self.conn.execute("UPDATE users SET password_hash = ?, failed = 0, locked_until = NULL WHERE username = ?",
                              (generate_password_hash(password), username))

    def set_role(self, username: str, role: str) -> None:
        username = self._require(username)
        if role not in ROLES:
            raise UserError(f"Role must be one of {ROLES}.")
        with self.conn:
            self.conn.execute("UPDATE users SET role = ? WHERE username = ?", (role, username))

    def set_disabled(self, username: str, disabled: bool) -> None:
        username = self._require(username)
        with self.conn:
            self.conn.execute("UPDATE users SET disabled = ? WHERE username = ?", (int(disabled), username))

    def authenticate(self, username: str, password: str) -> User:
        row = self._row(username)
        if row is None:
            check_password_hash(DUMMY_HASH, password)  # same work as a real check
            raise SignInFailed(WRONG)
        name, display, role, pw_hash, failed, locked_until, disabled = row
        now = self.clock()
        if locked_until and datetime.fromisoformat(locked_until) > now:
            raise SignInFailed(f"This account is locked after {MAX_FAILS} failed attempts. "
                               f"Try again in {LOCK_MINUTES} minutes.")
        if not check_password_hash(pw_hash, password) or disabled:
            failed = 0 if locked_until else failed  # a lock that has expired starts a fresh count
            failed += 1
            lock = (now + timedelta(minutes=LOCK_MINUTES)).isoformat() if failed >= MAX_FAILS else None
            with self.conn:
                self.conn.execute("UPDATE users SET failed = ?, locked_until = ? WHERE username = ?",
                                  (0 if lock else failed, lock, name))
            raise SignInFailed(WRONG)
        with self.conn:
            self.conn.execute("UPDATE users SET failed = 0, locked_until = NULL WHERE username = ?", (name,))
        return User(name, display, role, False)
