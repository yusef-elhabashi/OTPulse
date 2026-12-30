"""suppression, bypass, maintenance and out-of-service flags

Revision: 0002
Previous: 0001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_TABLES = ("alarm_events", "alarm_state_transitions")
_FLAGS = ("suppressed", "bypassed", "maintenance", "out_of_service")


def upgrade() -> None:
    # Plain ALTER TABLE: rebuilding these tables would cascade into the ones that refer to them.
    for table in _TABLES:
        for flag in _FLAGS:
            op.add_column(table, sa.Column(flag, sa.Boolean(), nullable=True))


def downgrade() -> None:
    for table in _TABLES:
        for flag in reversed(_FLAGS):
            op.drop_column(table, flag)
