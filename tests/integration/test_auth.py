"""Accounts, sessions, lockout and password handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from otpulse.db import models
from otpulse.db.engine import Database
from otpulse.domain.enums import Role
from otpulse.errors import AuthenticationError, InputError
from otpulse.security.auth import LOCK_DURATION, MAX_FAILED_ATTEMPTS, AuthService
from otpulse.security.permissions import ROLE_PERMISSIONS, Permission

GOOD = "correct horse battery"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 5, 1, 8, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def auth(database: Database, clock: Clock) -> AuthService:
    service = AuthService(database, idle_minutes=30, max_hours=12, clock=clock)
    service.create_first_administrator("Admin", "Ada", GOOD)
    return service


def fail(auth: AuthService, times: int, username: str = "admin") -> None:
    for _ in range(times):
        with pytest.raises(AuthenticationError):
            auth.sign_in(username, "wrong password")


def test_there_is_no_default_account(database: Database) -> None:
    service = AuthService(database)
    assert service.needs_setup()
    assert service.list_users() == []


def test_setup_works_only_once(auth: AuthService) -> None:
    assert not auth.needs_setup()
    with pytest.raises(AuthenticationError, match="already exists"):
        auth.create_first_administrator("second", "Eve", GOOD)


def test_neither_password_nor_token_is_stored(auth: AuthService, database: Database) -> None:
    token, _ = auth.sign_in("admin", GOOD)
    with database.reader() as session:
        user = session.scalars(select(models.User)).one()
        stored = session.scalars(select(models.UserSession)).one()
    assert user.password_hash.startswith("$argon2id$")
    assert GOOD not in user.password_hash
    assert token not in stored.token_hash
    database.dispose()
    raw = database.sqlite_path.read_bytes()
    assert GOOD.encode() not in raw
    assert token.encode() not in raw


def test_sign_in_resume_and_sign_out(auth: AuthService) -> None:
    token, actor = auth.sign_in("  ADMIN ", GOOD)
    assert (actor.username, actor.role) == ("admin", Role.ADMINISTRATOR)
    assert auth.resume(token) == actor
    auth.sign_out(token)
    assert auth.resume(token) is None
    assert auth.resume("made-up") is None
    assert auth.resume(None) is None


def test_refusals_do_not_reveal_whether_an_account_exists(auth: AuthService) -> None:
    messages = set()
    for username in ("admin", "nobody"):
        with pytest.raises(AuthenticationError) as refusal:
            auth.sign_in(username, "wrong password")
        messages.add(str(refusal.value))
    assert len(messages) == 1


def test_repeated_failures_lock_the_account_for_a_while(auth: AuthService, clock: Clock) -> None:
    fail(auth, MAX_FAILED_ATTEMPTS)
    with pytest.raises(AuthenticationError):
        auth.sign_in("admin", GOOD)
    clock.now += LOCK_DURATION + timedelta(seconds=1)
    assert auth.sign_in("admin", GOOD)


def test_a_successful_sign_in_resets_the_failure_count(auth: AuthService) -> None:
    fail(auth, MAX_FAILED_ATTEMPTS - 1)
    auth.sign_in("admin", GOOD)
    fail(auth, MAX_FAILED_ATTEMPTS - 1)
    assert auth.sign_in("admin", GOOD)


def test_idle_and_old_sessions_expire(auth: AuthService, clock: Clock) -> None:
    token, _ = auth.sign_in("admin", GOOD)
    for _ in range(3):
        clock.advance(minutes=25)
        assert auth.resume(token), "activity keeps the session alive"
    clock.advance(minutes=31)
    assert auth.resume(token) is None

    token, _ = auth.sign_in("admin", GOOD)
    for _ in range(25):
        clock.advance(minutes=28)
        auth.resume(token)
    clock.advance(minutes=28)
    assert auth.resume(token) is None, "the absolute limit applies even when active"


@pytest.mark.parametrize(
    "password",
    ["short", "aaaaaaaaaaaaaaaa", "my password 99 x", "admin-likes-tea", "x" * 200],
)
def test_weak_passwords_are_refused(database: Database, password: str) -> None:
    with pytest.raises(InputError):
        AuthService(database).create_first_administrator("admin", "Ada", password)


def test_changing_the_password_ends_every_session(auth: AuthService) -> None:
    token, actor = auth.sign_in("admin", GOOD)
    other, _ = auth.sign_in("admin", GOOD)
    with pytest.raises(AuthenticationError, match="current password"):
        auth.change_password(actor, "not it", "another fine phrase")
    auth.change_password(actor, GOOD, "another fine phrase")
    assert auth.resume(token) is None
    assert auth.resume(other) is None
    assert auth.sign_in("admin", "another fine phrase")


def test_role_change_and_deactivation_take_effect_at_once(
    auth: AuthService, database: Database
) -> None:
    with database.session() as session:
        user_id = auth.add_user(session, "eng", "Eng", Role.ENGINEER, "temporary phrase 1").id
    token, actor = auth.sign_in("eng", "temporary phrase 1")
    assert actor.must_change_password
    with database.session() as session:
        auth.update_user(session, user_id, Role.VIEWER, True)
    assert auth.resume(token) is None
    with database.session() as session:
        auth.update_user(session, user_id, Role.VIEWER, False)
    with pytest.raises(AuthenticationError):
        auth.sign_in("eng", "temporary phrase 1")


def test_the_last_administrator_cannot_be_removed(auth: AuthService, database: Database) -> None:
    admin = auth.list_users()[0]
    for role, active in ((Role.VIEWER, True), (Role.ADMINISTRATOR, False)):
        with pytest.raises(InputError, match="only active administrator"), database.session() as s:
            auth.update_user(s, admin.id, role, active)


def test_roles_build_on_each_other() -> None:
    viewer, engineer, admin = (
        ROLE_PERMISSIONS[role] for role in (Role.VIEWER, Role.ENGINEER, Role.ADMINISTRATOR)
    )
    assert viewer < engineer < admin == set(Permission)
    assert Permission.MANAGE_USERS not in engineer
    assert Permission.IMPORT_DATA not in viewer
