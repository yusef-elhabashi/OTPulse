"""initial schema

Revision: 0001
Previous:
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from otpulse.db import types

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("occurred_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=255), nullable=True),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    with op.batch_alter_table("audit_logs", schema=None) as batch_op:
        batch_op.create_index("ix_audit_logs_action", ["action"], unique=False)
        batch_op.create_index("ix_audit_logs_occurred_at", ["occurred_at"], unique=False)

    op.create_table(
        "data_sources",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "origin",
            sa.Enum(
                "IMPORTED",
                "SIMULATED",
                "OPCUA",
                name="origin",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("horizon", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("created_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_sources")),
        sa.UniqueConstraint("name", name=op.f("uq_data_sources_name")),
    )
    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=120), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_system_settings")),
    )
    op.create_table(
        "threshold_rules",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "metric",
            sa.Enum(
                "ALARM_COUNT",
                "CONCURRENT_ACTIVE",
                "ALARM_DURATION",
                "ACK_TIME",
                name="metric",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("threshold", sa.Double(), nullable=False),
        sa.Column("window_minutes", sa.Double(), nullable=True),
        sa.Column(
            "priority",
            sa.Enum(
                "CRITICAL",
                "HIGH",
                "MEDIUM",
                "LOW",
                name="priority",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("area", sa.String(length=120), nullable=True),
        sa.Column("equipment", sa.String(length=128), nullable=True),
        sa.Column("tag_contains", sa.String(length=128), nullable=True),
        sa.Column(
            "severity",
            sa.Enum(
                "CRITICAL",
                "HIGH",
                "MEDIUM",
                "LOW",
                name="severity",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_threshold_rules")),
        sa.UniqueConstraint("name", name=op.f("uq_threshold_rules_name")),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column(
            "role",
            sa.Enum(
                "ADMINISTRATOR",
                "ENGINEER",
                "VIEWER",
                name="role",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("must_change_password", sa.Boolean(), nullable=False),
        sa.Column("failed_attempts", sa.Integer(), nullable=False),
        sa.Column("locked_until", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("created_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("username", name=op.f("uq_users_username")),
    )
    op.create_table(
        "analysis_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("started_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("finished_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("horizon", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False),
        sa.Column("detection_count", sa.Integer(), nullable=False),
        sa.Column("correlation_count", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_analysis_runs_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analysis_runs")),
    )
    with op.batch_alter_table("analysis_runs", schema=None) as batch_op:
        batch_op.create_index("ix_analysis_runs_data_source_id", ["data_source_id"], unique=False)

    op.create_table(
        "areas",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_areas_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["areas.id"], name=op.f("fk_areas_parent_id_areas"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_areas")),
        sa.UniqueConstraint("data_source_id", "name", name=op.f("uq_areas_data_source_id_name")),
    )
    op.create_table(
        "import_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "FILE",
                "SIMULATION",
                "OPCUA",
                name="kind",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "COMPLETED",
                "COMPLETED_WITH_ISSUES",
                "FAILED",
                name="status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("file_name", sa.String(length=255), nullable=True),
        sa.Column("file_format", sa.String(length=16), nullable=True),
        sa.Column("file_sha256", sa.String(length=64), nullable=True),
        sa.Column("mapping", sa.JSON(), nullable=True),
        sa.Column("options", sa.JSON(), nullable=True),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("accepted_records", sa.Integer(), nullable=False),
        sa.Column("rejected_rows", sa.Integer(), nullable=False),
        sa.Column("duplicate_records", sa.Integer(), nullable=False),
        sa.Column("warning_count", sa.Integer(), nullable=False),
        sa.Column("events_created", sa.Integer(), nullable=False),
        sa.Column("first_record_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("last_record_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("started_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("finished_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_import_jobs_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_jobs")),
    )
    with op.batch_alter_table("import_jobs", schema=None) as batch_op:
        batch_op.create_index("ix_import_jobs_data_source_id", ["data_source_id"], unique=False)
        batch_op.create_index("ix_import_jobs_file_sha256", ["file_sha256"], unique=False)

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("expires_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_sessions_token_hash")),
    )
    with op.batch_alter_table("user_sessions", schema=None) as batch_op:
        batch_op.create_index("ix_user_sessions_user_id", ["user_id"], unique=False)

    op.create_table(
        "equipment",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("area_id", sa.Integer(), nullable=False),
        sa.Column("tag", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column(
            "equipment_type",
            sa.Enum(
                "PUMP",
                "MOTOR",
                "TANK",
                "VALVE",
                "FLOW_SENSOR",
                "PRESSURE_SENSOR",
                "TEMPERATURE_SENSOR",
                "LEVEL_SENSOR",
                "OTHER",
                name="equipment_type",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["area_id"], ["areas.id"], name=op.f("fk_equipment_area_id_areas"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_equipment_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["equipment.id"],
            name=op.f("fk_equipment_parent_id_equipment"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_equipment")),
        sa.UniqueConstraint("data_source_id", "tag", name=op.f("uq_equipment_data_source_id_tag")),
    )
    with op.batch_alter_table("equipment", schema=None) as batch_op:
        batch_op.create_index("ix_equipment_area_id", ["area_id"], unique=False)

    op.create_table(
        "import_issues",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("import_job_id", sa.Integer(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=True),
        sa.Column(
            "severity",
            sa.Enum(
                "ERROR",
                "WARNING",
                "DUPLICATE",
                name="severity",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("field", sa.String(length=64), nullable=True),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("raw_record", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["import_job_id"],
            ["import_jobs.id"],
            name=op.f("fk_import_issues_import_job_id_import_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_issues")),
    )
    with op.batch_alter_table("import_issues", schema=None) as batch_op:
        batch_op.create_index(
            "ix_import_issues_import_job_id", ["import_job_id", "severity"], unique=False
        )

    op.create_table(
        "alarm_definitions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("equipment_id", sa.Integer(), nullable=False),
        sa.Column("tag", sa.String(length=128), nullable=False),
        sa.Column("condition", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "priority",
            sa.Enum(
                "CRITICAL",
                "HIGH",
                "MEDIUM",
                "LOW",
                name="priority",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("setpoint", sa.Double(), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_alarm_definitions_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["equipment_id"],
            ["equipment.id"],
            name=op.f("fk_alarm_definitions_equipment_id_equipment"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alarm_definitions")),
        sa.UniqueConstraint(
            "data_source_id",
            "tag",
            "condition",
            name=op.f("uq_alarm_definitions_data_source_id_tag_condition"),
        ),
    )
    with op.batch_alter_table("alarm_definitions", schema=None) as batch_op:
        batch_op.create_index("ix_alarm_definitions_equipment_id", ["equipment_id"], unique=False)
        batch_op.create_index("ix_alarm_definitions_tag", ["tag"], unique=False)

    op.create_table(
        "event_correlations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "method",
            sa.Enum(
                "TIME",
                "EQUIPMENT",
                "AREA",
                "SEQUENCE",
                "CAUSAL_CANDIDATE",
                name="method",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=400), nullable=False),
        sa.Column("shared_equipment_id", sa.Integer(), nullable=True),
        sa.Column("shared_area_id", sa.Integer(), nullable=True),
        sa.Column("window_start", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("window_end", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("strength", sa.Double(), nullable=False),
        sa.Column("strength_parts", sa.JSON(), nullable=False),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False),
        sa.Column("created_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_event_correlations_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_event_correlations_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shared_area_id"],
            ["areas.id"],
            name=op.f("fk_event_correlations_shared_area_id_areas"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shared_equipment_id"],
            ["equipment.id"],
            name=op.f("fk_event_correlations_shared_equipment_id_equipment"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_event_correlations")),
        sa.UniqueConstraint(
            "data_source_id",
            "fingerprint",
            name=op.f("uq_event_correlations_data_source_id_fingerprint"),
        ),
    )
    with op.batch_alter_table("event_correlations", schema=None) as batch_op:
        batch_op.create_index(
            "ix_event_correlations_lookup",
            ["data_source_id", "method", "window_start"],
            unique=False,
        )

    op.create_table(
        "alarm_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("definition_id", sa.Integer(), nullable=False),
        sa.Column("activation_key", sa.String(length=64), nullable=False),
        sa.Column(
            "priority",
            sa.Enum(
                "CRITICAL",
                "HIGH",
                "MEDIUM",
                "LOW",
                name="priority",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "state",
            sa.Enum(
                "NORMAL",
                "ACTIVE_UNACK",
                "ACTIVE_ACK",
                "CLEARED_UNACK",
                "CLEARED_ACK",
                "ENDED_UNKNOWN",
                name="state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("activated_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("cleared_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by", sa.String(length=120), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("value", sa.Double(), nullable=True),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_alarm_events_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["definition_id"],
            ["alarm_definitions.id"],
            name=op.f("fk_alarm_events_definition_id_alarm_definitions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alarm_events")),
        sa.UniqueConstraint(
            "data_source_id",
            "activation_key",
            name=op.f("uq_alarm_events_data_source_id_activation_key"),
        ),
    )
    with op.batch_alter_table("alarm_events", schema=None) as batch_op:
        batch_op.create_index(
            "ix_alarm_events_definition_activated", ["definition_id", "activated_at"], unique=False
        )
        batch_op.create_index(
            "ix_alarm_events_priority_activated", ["priority", "activated_at"], unique=False
        )
        batch_op.create_index(
            "ix_alarm_events_source_activated", ["data_source_id", "activated_at"], unique=False
        )
        batch_op.create_index("ix_alarm_events_state", ["state"], unique=False)

    op.create_table(
        "detection_results",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "algorithm",
            sa.Enum(
                "ALARM_FLOOD",
                "CHATTERING",
                "STANDING",
                "REPEATED",
                "BURST",
                "THRESHOLD",
                name="algorithm",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "severity",
            sa.Enum(
                "CRITICAL",
                "HIGH",
                "MEDIUM",
                "LOW",
                name="severity",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("subject", sa.String(length=300), nullable=False),
        sa.Column("definition_id", sa.Integer(), nullable=True),
        sa.Column("equipment_id", sa.Integer(), nullable=True),
        sa.Column("area_id", sa.Integer(), nullable=True),
        sa.Column("window_start", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("window_end", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("triggered_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("detected_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("ongoing", sa.Boolean(), nullable=False),
        sa.Column("thresholds", sa.JSON(), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["area_id"],
            ["areas.id"],
            name=op.f("fk_detection_results_area_id_areas"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_detection_results_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["definition_id"],
            ["alarm_definitions.id"],
            name=op.f("fk_detection_results_definition_id_alarm_definitions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["equipment_id"],
            ["equipment.id"],
            name=op.f("fk_detection_results_equipment_id_equipment"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["analysis_runs.id"],
            name=op.f("fk_detection_results_run_id_analysis_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_detection_results")),
        sa.UniqueConstraint(
            "data_source_id",
            "fingerprint",
            name=op.f("uq_detection_results_data_source_id_fingerprint"),
        ),
    )
    with op.batch_alter_table("detection_results", schema=None) as batch_op:
        batch_op.create_index(
            "ix_detection_results_lookup",
            ["data_source_id", "algorithm", "window_start"],
            unique=False,
        )

    op.create_table(
        "alarm_state_transitions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("data_source_id", sa.Integer(), nullable=False),
        sa.Column("definition_id", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=True),
        sa.Column("import_job_id", sa.Integer(), nullable=False),
        sa.Column(
            "action",
            sa.Enum(
                "ACTIVATE",
                "ACKNOWLEDGE",
                "CLEAR",
                name="action",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "from_state",
            sa.Enum(
                "NORMAL",
                "ACTIVE_UNACK",
                "ACTIVE_ACK",
                "CLEARED_UNACK",
                "CLEARED_ACK",
                "ENDED_UNKNOWN",
                name="from_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column(
            "to_state",
            sa.Enum(
                "NORMAL",
                "ACTIVE_UNACK",
                "ACTIVE_ACK",
                "CLEARED_UNACK",
                "CLEARED_ACK",
                "ENDED_UNKNOWN",
                name="to_state",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column(
            "anomaly",
            sa.Enum(
                "ORPHAN_ACK",
                "ORPHAN_CLEAR",
                "REDUNDANT_ACK",
                "REDUNDANT_CLEAR",
                "MISSING_CLEAR",
                name="anomaly",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("occurred_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("occurrence_at", types.UtcDateTime(timezone=True), nullable=True),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "priority",
            sa.Enum(
                "CRITICAL",
                "HIGH",
                "MEDIUM",
                "LOW",
                name="priority",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("value", sa.Double(), nullable=True),
        sa.Column("operator", sa.String(length=120), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("source_event_id", sa.String(length=128), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["data_source_id"],
            ["data_sources.id"],
            name=op.f("fk_alarm_state_transitions_data_source_id_data_sources"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["definition_id"],
            ["alarm_definitions.id"],
            name=op.f("fk_alarm_state_transitions_definition_id_alarm_definitions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["alarm_events.id"],
            name=op.f("fk_alarm_state_transitions_event_id_alarm_events"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["import_job_id"],
            ["import_jobs.id"],
            name=op.f("fk_alarm_state_transitions_import_job_id_import_jobs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alarm_state_transitions")),
        sa.UniqueConstraint(
            "data_source_id",
            "fingerprint",
            name=op.f("uq_alarm_state_transitions_data_source_id_fingerprint"),
        ),
    )
    with op.batch_alter_table("alarm_state_transitions", schema=None) as batch_op:
        batch_op.create_index(
            "ix_alarm_state_transitions_definition_time",
            ["definition_id", "occurred_at"],
            unique=False,
        )
        batch_op.create_index("ix_alarm_state_transitions_event_id", ["event_id"], unique=False)
        batch_op.create_index(
            "ix_alarm_state_transitions_import_job_id", ["import_job_id"], unique=False
        )
        batch_op.create_index(
            "ix_alarm_state_transitions_source_time",
            ["data_source_id", "occurred_at"],
            unique=False,
        )

    op.create_table(
        "detection_evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("detection_id", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("occurred_at", types.UtcDateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["detection_id"],
            ["detection_results.id"],
            name=op.f("fk_detection_evidence_detection_id_detection_results"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["alarm_events.id"],
            name=op.f("fk_detection_evidence_event_id_alarm_events"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_detection_evidence")),
    )
    with op.batch_alter_table("detection_evidence", schema=None) as batch_op:
        batch_op.create_index(
            "ix_detection_evidence_detection_id", ["detection_id", "position"], unique=False
        )
        batch_op.create_index("ix_detection_evidence_event_id", ["event_id"], unique=False)

    op.create_table(
        "event_correlation_members",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("correlation_id", sa.Integer(), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("group_index", sa.Integer(), nullable=False),
        sa.Column("offset_seconds", sa.Double(), nullable=False),
        sa.Column("role", sa.String(length=48), nullable=False),
        sa.ForeignKeyConstraint(
            ["correlation_id"],
            ["event_correlations.id"],
            name=op.f("fk_event_correlation_members_correlation_id_event_correlations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["alarm_events.id"],
            name=op.f("fk_event_correlation_members_event_id_alarm_events"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_event_correlation_members")),
    )
    with op.batch_alter_table("event_correlation_members", schema=None) as batch_op:
        batch_op.create_index(
            "ix_event_correlation_members_correlation_id",
            ["correlation_id", "position"],
            unique=False,
        )
        batch_op.create_index("ix_event_correlation_members_event_id", ["event_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("event_correlation_members", schema=None) as batch_op:
        batch_op.drop_index("ix_event_correlation_members_event_id")
        batch_op.drop_index("ix_event_correlation_members_correlation_id")

    op.drop_table("event_correlation_members")
    with op.batch_alter_table("detection_evidence", schema=None) as batch_op:
        batch_op.drop_index("ix_detection_evidence_event_id")
        batch_op.drop_index("ix_detection_evidence_detection_id")

    op.drop_table("detection_evidence")
    with op.batch_alter_table("alarm_state_transitions", schema=None) as batch_op:
        batch_op.drop_index("ix_alarm_state_transitions_source_time")
        batch_op.drop_index("ix_alarm_state_transitions_import_job_id")
        batch_op.drop_index("ix_alarm_state_transitions_event_id")
        batch_op.drop_index("ix_alarm_state_transitions_definition_time")

    op.drop_table("alarm_state_transitions")
    with op.batch_alter_table("detection_results", schema=None) as batch_op:
        batch_op.drop_index("ix_detection_results_lookup")

    op.drop_table("detection_results")
    with op.batch_alter_table("alarm_events", schema=None) as batch_op:
        batch_op.drop_index("ix_alarm_events_state")
        batch_op.drop_index("ix_alarm_events_source_activated")
        batch_op.drop_index("ix_alarm_events_priority_activated")
        batch_op.drop_index("ix_alarm_events_definition_activated")

    op.drop_table("alarm_events")
    with op.batch_alter_table("event_correlations", schema=None) as batch_op:
        batch_op.drop_index("ix_event_correlations_lookup")

    op.drop_table("event_correlations")
    with op.batch_alter_table("alarm_definitions", schema=None) as batch_op:
        batch_op.drop_index("ix_alarm_definitions_tag")
        batch_op.drop_index("ix_alarm_definitions_equipment_id")

    op.drop_table("alarm_definitions")
    with op.batch_alter_table("import_issues", schema=None) as batch_op:
        batch_op.drop_index("ix_import_issues_import_job_id")

    op.drop_table("import_issues")
    with op.batch_alter_table("equipment", schema=None) as batch_op:
        batch_op.drop_index("ix_equipment_area_id")

    op.drop_table("equipment")
    with op.batch_alter_table("user_sessions", schema=None) as batch_op:
        batch_op.drop_index("ix_user_sessions_user_id")

    op.drop_table("user_sessions")
    with op.batch_alter_table("import_jobs", schema=None) as batch_op:
        batch_op.drop_index("ix_import_jobs_file_sha256")
        batch_op.drop_index("ix_import_jobs_data_source_id")

    op.drop_table("import_jobs")
    op.drop_table("areas")
    with op.batch_alter_table("analysis_runs", schema=None) as batch_op:
        batch_op.drop_index("ix_analysis_runs_data_source_id")

    op.drop_table("analysis_runs")
    op.drop_table("users")
    op.drop_table("threshold_rules")
    op.drop_table("system_settings")
    op.drop_table("data_sources")
    with op.batch_alter_table("audit_logs", schema=None) as batch_op:
        batch_op.drop_index("ix_audit_logs_occurred_at")
        batch_op.drop_index("ix_audit_logs_action")

    op.drop_table("audit_logs")
