"""Exception hierarchy.

Every error raised on purpose derives from :class:`OTPulseError`, and its message is
written for the person using the application. Anything else reaching the UI is a defect:
it is logged with a traceback and shown as a generic failure.
"""

from __future__ import annotations


class OTPulseError(Exception):
    """Base class for expected, user-presentable errors."""


class ConfigurationError(OTPulseError):
    """The application or one of its settings is configured incorrectly."""


class InputError(OTPulseError):
    """A value supplied by the user is not acceptable."""


class NotFoundError(OTPulseError):
    """A requested record does not exist."""


class IngestionError(OTPulseError):
    """A file or stream could not be imported."""


class UnsafeFileError(IngestionError):
    """An uploaded file was refused before its content was processed."""


class AuthenticationError(OTPulseError):
    """Sign-in failed or the session is no longer valid."""


class PermissionDeniedError(OTPulseError):
    """The signed-in user's role does not allow the action."""


class SimulationError(OTPulseError):
    """The simulator was asked to do something its current state does not allow."""


class ConnectivityError(OTPulseError):
    """An optional external data source could not be used."""


class DatabaseError(OTPulseError):
    """A database maintenance operation failed."""
