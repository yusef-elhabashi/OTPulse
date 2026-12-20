"""Alembic environment. The connection is always supplied by :mod:`otpulse.db.migrate`."""

from __future__ import annotations

from alembic import context

from otpulse.db import models  # noqa: F401  (registers every table)
from otpulse.db.base import Base

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("Run migrations with 'python -m otpulse init-db' or otpulse.db.migrate")

context.configure(
    connection=connection,
    target_metadata=Base.metadata,
    render_as_batch=connection.dialect.name == "sqlite",
    compare_type=True,
    user_module_prefix="types.",
)
with context.begin_transaction():
    context.run_migrations()
