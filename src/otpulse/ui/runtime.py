"""The one application instance shared by the web server and every dashboard session."""

from __future__ import annotations

from functools import lru_cache

from otpulse.application import Application
from otpulse.config import get_config

SESSION_COOKIE = "otpulse_session"


@lru_cache(maxsize=1)
def get_application() -> Application:
    return Application(get_config())
