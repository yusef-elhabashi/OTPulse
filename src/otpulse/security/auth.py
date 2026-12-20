"""Sign-in, sessions and account management.

* Passwords are stored as Argon2id hashes only.
* Session tokens are random 256-bit values. The database keeps their SHA-256 hash, so a
  copied database does not contain usable sessions.
* Five failed attempts lock an account for 15 minutes. Every refusal gives the same message,
  so it does not reveal which usernames exist or are locked.
* Changing a role or password, or deactivating an account, ends its sessions at once.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, joinedload

from otpulse.db.base import utc_now
from otpulse.db.engine import Database
from otpulse.db.models import User, UserSession
from otpulse.domain.enums import Role
from otpulse.errors import AuthenticationError, InputError, NotFoundError
from otpulse.security.audit import record
from otpulse.security.passwords import check_policy, hash_password, needs_rehash, verify_password
from otpulse.security.permissions import Actor

MAX_FAILED_ATTEMPTS = 5
LOCK_DURATION = timedelta(minutes=15)
_USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")
_REFUSED = "The username or password is wrong, or the account is locked for a few minutes."


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _actor(user: User) -> Actor:
    return Actor(user.id, user.username, user.display_name, user.role, user.must_change_password)


class AuthService:
    def __init__(
        self,
        database: Database,
        idle_minutes: int = 30,
        max_hours: int = 12,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._database = database
        self._idle = timedelta(minutes=idle_minutes)
        self._lifetime = timedelta(hours=max_hours)
        self._now = clock
        self._decoy_hash = hash_password(secrets.token_urlsafe(16))

    # --- first start ----------------------------------------------------------------------

    def needs_setup(self) -> bool:
        """Whether no account exists yet. There are no default credentials."""
        with self._database.reader() as session:
            return session.scalar(select(User.id).limit(1)) is None

    def create_first_administrator(self, username: str, display_name: str, password: str) -> Actor:
        with self._database.session() as session:
            if session.scalar(select(User.id).limit(1)) is not None:
                raise AuthenticationError("An administrator already exists. Sign in instead.")
            user = self._add_user(session, username, display_name, Role.ADMINISTRATOR, password)
            record(session, user.username, "user.setup", user.username)
            return _actor(user)

    # --- sessions -------------------------------------------------------------------------

    def sign_in(self, username: str, password: str) -> tuple[str, Actor]:
        """Return a session token and the user, or raise :class:`AuthenticationError`."""
        name = username.strip().lower()
        with self._database.reader() as session:
            user = session.scalar(select(User).where(User.username == name))
        usable = user is not None and user.is_active and not self._locked(user)
        stored = user.password_hash if user is not None and usable else self._decoy_hash
        # Always verify, so unknown and locked accounts take as long as real ones.
        correct = verify_password(stored, password) and usable
        if user is None or not correct:
            self._refuse(name, user.id if user is not None and usable else None)
            raise AuthenticationError(_REFUSED)

        token = secrets.token_urlsafe(32)
        now = self._now()
        with self._database.session() as session:
            account = session.get_one(User, user.id)
            account.failed_attempts = 0
            account.locked_until = None
            account.last_login_at = now
            if needs_rehash(account.password_hash):
                account.password_hash = hash_password(password)
            session.add(
                UserSession(
                    user_id=account.id,
                    token_hash=_token_hash(token),
                    created_at=now,
                    last_seen_at=now,
                    expires_at=now + self._lifetime,
                )
            )
            record(session, account.username, "session.sign_in")
            return token, _actor(account)

    def _locked(self, user: User) -> bool:
        return user.locked_until is not None and user.locked_until > self._now()

    def _refuse(self, name: str, user_id: int | None) -> None:
        with self._database.session() as session:
            if user_id is not None:
                user = session.get_one(User, user_id)
                user.failed_attempts += 1
                if user.failed_attempts >= MAX_FAILED_ATTEMPTS:
                    user.failed_attempts = 0
                    user.locked_until = self._now() + LOCK_DURATION
                    record(session, name, "session.locked", name)
            record(session, name, "session.sign_in", succeeded=False)

    def resume(self, token: str | None) -> Actor | None:
        """The user of a live session, or None. Extends the idle timeout."""
        if not token:
            return None
        now = self._now()
        with self._database.reader() as session:
            found = session.scalar(
                select(UserSession)
                .where(UserSession.token_hash == _token_hash(token))
                .options(joinedload(UserSession.user))
            )
        if (
            found is None
            or found.revoked_at is not None
            or found.expires_at <= now
            or now - found.last_seen_at > self._idle
            or not found.user.is_active
        ):
            return None
        if now - found.last_seen_at > timedelta(minutes=1):  # avoid a write per page view
            with self._database.session() as session:
                session.get_one(UserSession, found.id).last_seen_at = now
        return _actor(found.user)

    def sign_out(self, token: str | None) -> None:
        if not token:
            return
        with self._database.session() as session:
            found = session.scalar(
                select(UserSession)
                .where(UserSession.token_hash == _token_hash(token))
                .options(joinedload(UserSession.user))
            )
            if found is not None and found.revoked_at is None:
                found.revoked_at = self._now()
                record(session, found.user.username, "session.sign_out")

    def active_sessions(self) -> list[UserSession]:
        now = self._now()
        with self._database.reader() as session:
            return list(
                session.scalars(
                    select(UserSession)
                    .where(
                        UserSession.revoked_at.is_(None),
                        UserSession.expires_at > now,
                        UserSession.last_seen_at > now - self._idle,
                    )
                    .options(joinedload(UserSession.user))
                    .order_by(UserSession.last_seen_at.desc())
                )
            )

    def _end_sessions(self, session: Session, user_id: int) -> None:
        session.execute(
            update(UserSession)
            .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=self._now())
        )

    def end_sessions_of(self, session: Session, user_id: int) -> str:
        user = self._user(session, user_id)
        self._end_sessions(session, user_id)
        return user.username

    # --- own password ---------------------------------------------------------------------

    def change_password(self, actor: Actor, current: str, new: str) -> None:
        """Change one's own password. All sessions end, so the user signs in again."""
        with self._database.reader() as session:
            user = session.get(User, actor.user_id) if actor.user_id else None
        if user is None or not verify_password(user.password_hash, current):
            with self._database.session() as session:
                record(session, actor.username, "user.change_password", succeeded=False)
            raise AuthenticationError("The current password is wrong.")
        if new == current:
            raise InputError("Choose a password you are not using now.")
        check_policy(new, user.username)
        with self._database.session() as session:
            account = session.get_one(User, user.id)
            account.password_hash = hash_password(new)
            account.must_change_password = False
            self._end_sessions(session, account.id)
            record(session, actor.username, "user.change_password", actor.username)

    # --- administration (called by the application service after its permission check) ------

    def list_users(self) -> list[User]:
        with self._database.reader() as session:
            return list(session.scalars(select(User).order_by(User.username)))

    def add_user(
        self, session: Session, username: str, display_name: str, role: Role, password: str
    ) -> User:
        """Create an account whose temporary password must be changed at first sign-in."""
        user = self._add_user(session, username, display_name, role, password)
        user.must_change_password = True
        return user

    def _add_user(
        self, session: Session, username: str, display_name: str, role: Role, password: str
    ) -> User:
        name = username.strip().lower()
        if not _USERNAME.fullmatch(name):
            raise InputError(
                "Usernames have 3 to 64 characters: letters, digits, dots, hyphens, underscores."
            )
        check_policy(password, name)
        if session.scalar(select(User.id).where(User.username == name)) is not None:
            raise InputError(f'The username "{name}" is taken.')
        user = User(
            username=name,
            display_name=display_name.strip()[:120] or name,
            role=role,
            password_hash=hash_password(password),
        )
        session.add(user)
        session.flush()
        return user

    def update_user(self, session: Session, user_id: int, role: Role, is_active: bool) -> User:
        user = self._user(session, user_id)
        loses_admin = (
            user.role is Role.ADMINISTRATOR
            and user.is_active
            and (role is not Role.ADMINISTRATOR or not is_active)
        )
        if loses_admin and self._administrators(session) <= 1:
            raise InputError("This is the only active administrator. Appoint another one first.")
        if user.role is not role or user.is_active is not is_active:
            self._end_sessions(session, user_id)
        user.role, user.is_active = role, is_active
        return user

    def reset_password(self, session: Session, user_id: int, password: str) -> User:
        user = self._user(session, user_id)
        check_policy(password, user.username)
        user.password_hash = hash_password(password)
        user.must_change_password = True
        user.failed_attempts, user.locked_until = 0, None
        self._end_sessions(session, user_id)
        return user

    @staticmethod
    def _user(session: Session, user_id: int) -> User:
        user = session.get(User, user_id)
        if user is None:
            raise NotFoundError("That user no longer exists.")
        return user

    @staticmethod
    def _administrators(session: Session) -> int:
        return (
            session.scalar(
                select(func.count())
                .select_from(User)
                .where(User.role == Role.ADMINISTRATOR, User.is_active)
            )
            or 0
        )
