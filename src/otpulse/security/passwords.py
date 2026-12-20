"""Password policy and Argon2id hashing."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from otpulse.errors import InputError

MIN_LENGTH, MAX_LENGTH = 12, 128
_COMMON_PARTS = ("password", "passw0rd", "qwerty", "123456", "otpulse", "letmein", "welcome")
_hasher = PasswordHasher()


def check_policy(password: str, username: str) -> None:
    """Raise :class:`InputError` with the first rule the password breaks."""
    lowered = password.lower()
    if len(password) < MIN_LENGTH:
        raise InputError(f"Use at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        raise InputError(f"Use at most {MAX_LENGTH} characters.")
    if len(set(password)) < 5:
        raise InputError("Use more different characters.")
    if username and username.lower() in lowered:
        raise InputError("The password must not contain the username.")
    if any(part in lowered for part in _COMMON_PARTS):
        raise InputError("The password contains a word that is tried first. Choose another.")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    """Whether the hash was made with weaker parameters than the current ones."""
    return _hasher.check_needs_rehash(stored)
