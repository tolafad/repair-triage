"""Section M of docs/test-plan.md: per-user sign-in and roles (store level). No AWS."""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from app.users import LOCK_MINUTES, MAX_FAILS, SignInFailed, UserError, UserStore

PW = "correct horse battery"


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def users(tmp_path, clock):
    u = UserStore(tmp_path / "users.sqlite", clock=clock)
    u.add("alice", "Alice Editor", "editor", PW)
    u.add("bob", "Bob Officer", "officer", PW + "!")
    return u


def test_m1_correct_password_returns_user(users):
    u = users.authenticate("alice", PW)
    assert (u.username, u.display_name, u.role) == ("alice", "Alice Editor", "editor")


def test_m1_username_is_case_insensitive_and_trimmed(users):
    assert users.authenticate("  Alice ", PW).username == "alice"


def test_m2_same_message_for_wrong_password_and_unknown_user(users):
    with pytest.raises(SignInFailed) as wrong:
        users.authenticate("alice", "not the password")
    with pytest.raises(SignInFailed) as unknown:
        users.authenticate("nobody", "not the password")
    assert str(wrong.value) == str(unknown.value) == "Wrong username or password."


def test_m2_unknown_user_still_checks_a_hash(users, monkeypatch):
    import app.users as mod
    checked = []
    real = mod.check_password_hash
    monkeypatch.setattr(mod, "check_password_hash", lambda h, p: checked.append(h) or real(h, p))
    with pytest.raises(SignInFailed):
        users.authenticate("nobody", "whatever password")
    assert checked == [mod.DUMMY_HASH]


def test_m3_lock_after_five_failures(users, clock):
    for _ in range(MAX_FAILS):
        with pytest.raises(SignInFailed):
            users.authenticate("alice", "wrong password!")
    with pytest.raises(SignInFailed, match="locked"):
        users.authenticate("alice", PW)  # right password, still locked
    clock.now += timedelta(minutes=LOCK_MINUTES, seconds=1)
    assert users.authenticate("alice", PW).username == "alice"


def test_m3_success_resets_the_count(users):
    for _ in range(MAX_FAILS - 1):
        with pytest.raises(SignInFailed):
            users.authenticate("alice", "wrong password!")
    users.authenticate("alice", PW)
    for _ in range(MAX_FAILS - 1):
        with pytest.raises(SignInFailed, match="Wrong"):
            users.authenticate("alice", "wrong password!")


def test_m3_lock_is_per_user(users):
    for _ in range(MAX_FAILS):
        with pytest.raises(SignInFailed):
            users.authenticate("alice", "wrong password!")
    assert users.authenticate("bob", PW + "!").username == "bob"


def test_m4_only_salted_hashes_stored(users, tmp_path):
    users.add("carol", "Carol", "officer", PW)  # same password as alice
    rows = sqlite3.connect(tmp_path / "users.sqlite").execute(
        "SELECT username, password_hash FROM users").fetchall()
    hashes = dict(rows)
    assert hashes["alice"] != hashes["carol"]
    assert all(h.startswith("scrypt:") for h in hashes.values())
    dump = "\n".join(sqlite3.connect(tmp_path / "users.sqlite").iterdump())
    assert PW not in dump


def test_m5_disabled_user_cannot_sign_in(users):
    users.set_disabled("bob", True)
    with pytest.raises(SignInFailed):
        users.authenticate("bob", PW + "!")
    assert users.get("bob").disabled
    users.set_disabled("bob", False)
    assert users.authenticate("bob", PW + "!")


@pytest.mark.parametrize("username, password", [
    ("dave", "short"),                       # under 12 characters
    ("dave", "dave-is-my-password"),         # contains the username
    ("Not Valid!", "a long enough password"),  # bad username
])
def test_m6_password_and_username_rules(users, username, password):
    with pytest.raises(UserError):
        users.add(username, "Dave", "officer", password)


def test_m6_unknown_role_and_duplicate_user_refused(users):
    with pytest.raises(UserError):
        users.add("dave", "Dave", "admin", "a long enough password")
    with pytest.raises(UserError):
        users.add("alice", "Alice again", "officer", "a long enough password")


def test_set_password_and_role(users):
    users.set_password("bob", "a brand new password")
    assert users.authenticate("bob", "a brand new password").role == "officer"
    users.set_role("bob", "editor")
    assert users.get("bob").role == "editor"
    with pytest.raises(UserError):
        users.set_role("bob", "admin")
    with pytest.raises(UserError):
        users.set_password("nobody", "a brand new password")


def test_list_users_has_no_hashes(users):
    listed = users.list()
    assert [u.username for u in listed] == ["alice", "bob"]
    assert not any(hasattr(u, "password_hash") for u in listed)
