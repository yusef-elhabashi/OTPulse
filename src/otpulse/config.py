"""Process configuration, read from environment variables prefixed ``OTPULSE_``.

Values users change while the application runs (thresholds, display options) are not
here: they live in the ``system_settings`` table, see :mod:`otpulse.system.settings`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_PORT = 8501


def _default_home() -> Path:
    """Use the source checkout when running from one, otherwise the user's home."""
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "pyproject.toml").is_file():
        return checkout
    return Path.home() / ".otpulse"


class AppConfig(BaseSettings):
    """Paths, limits and database location for one OTPulse process."""

    model_config = SettingsConfigDict(env_prefix="OTPULSE_", env_file=".env", extra="ignore")

    home: Path = Field(default_factory=_default_home)
    database_url: str | None = None
    log_level: str = "INFO"
    max_upload_mb: int = Field(default=50, ge=1, le=1024)
    max_import_rows: int = Field(default=500_000, ge=1)
    bind_address: str = "127.0.0.1"
    """Address the dashboard listens on. Change it only behind a TLS reverse proxy."""
    allowed_hosts: tuple[str, ...] = ()
    """Extra host names the dashboard answers to, as a JSON list."""
    session_idle_minutes: int = Field(default=30, ge=1)
    session_max_hours: int = Field(default=12, ge=1)

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def log_dir(self) -> Path:
        return self.home / "logs"

    @property
    def backup_dir(self) -> Path:
        return self.home / "backups"

    @property
    def sqlalchemy_url(self) -> str:
        """The configured URL, or the default local SQLite file."""
        return self.database_url or f"sqlite:///{(self.data_dir / 'otpulse.db').as_posix()}"

    def ensure_directories(self) -> None:
        for path in (self.data_dir, self.log_dir, self.backup_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    """Return the process-wide configuration."""
    return AppConfig()
