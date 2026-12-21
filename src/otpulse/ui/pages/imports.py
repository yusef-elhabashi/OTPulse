"""Data Imports: upload, map, check, then store. Nothing is stored before the last step."""

from __future__ import annotations

from zoneinfo import available_timezones

import pandas as pd
import streamlit as st

from otpulse.db.models import ImportJob
from otpulse.domain.enums import (
    AlarmAction,
    DataOrigin,
    ImportKind,
    ImportStatus,
    IssueSeverity,
    Priority,
)
from otpulse.domain.references import import_ref
from otpulse.errors import OTPulseError
from otpulse.ingestion.mapping import ColumnMapping
from otpulse.ingestion.normalizer import ImportOptions
from otpulse.ingestion.schema import FIELDS
from otpulse.ingestion.service import ImportDraft, ImportPreview
from otpulse.ingestion.timestamps import DateOrder
from otpulse.security.permissions import Permission
from otpulse.ui.components.parts import empty, facts, note, panel, status_dot
from otpulse.ui.components.tables import TIME_COLUMN, data_table, priority_label
from otpulse.ui.context import NEXT_SOURCE, Context

_RESULT, _UPLOADER = "import_result", "import_uploader"
_NEW = "New data source"


def render(ctx: Context) -> None:
    new, history = st.tabs(["New import", "Import history"])
    with new:
        if ctx.can(Permission.IMPORT_DATA):
            _new_import(ctx)
        else:
            empty("Your role cannot import data", "Ask an engineer or administrator.")
    with history:
        _history(ctx)


def _new_import(ctx: Context) -> None:
    result = st.session_state.pop(_RESULT, None)
    if result:
        st.success(result)
    version = st.session_state.setdefault(_UPLOADER, 0)
    with panel("upload", "1. Choose a file"):
        upload = st.file_uploader(
            "Alarm log",
            type=["csv", "xlsx", "json"],
            key=f"upload_{version}",
            label_visibility="collapsed",
            max_upload_size=ctx.app.config.max_upload_mb,
        )
        note(
            "CSV, Excel and JSON. One row per state change, or one row per alarm with "
            "acknowledge and clear times. Files are read as text and never executed."
        )
    if upload is None:
        return
    try:
        draft = _read(ctx, upload.file_id, upload.name, upload.getvalue())
    except OTPulseError as error:
        st.error(str(error))
        return
    for remark in draft.table.notes:
        st.info(remark)

    with panel("mapping", "2. Map the columns", f"{len(draft.table.rows):,} rows in the file"):
        mapping = _map_columns(draft)
        options, source = _choose_options(ctx, draft, mapping)
    if options is None:
        return
    with panel("preview", "3. Check the result"):
        try:
            preview = ctx.app.preview_import(draft, mapping, options, source)
        except OTPulseError as error:
            st.error(str(error))
            return
        _show_preview(ctx, preview)
        fresh = len(preview.normalized.records) - preview.already_stored
        if fresh <= 0:
            st.warning("There is nothing new to store.")
            return
        if st.button(f"Store {fresh:,} records", type="primary", icon=":material/database:"):
            _commit(ctx, draft, mapping, options, source)


def _read(ctx: Context, file_id: str, name: str, data: bytes) -> ImportDraft:
    """Parse the upload once; later interactions reuse it."""
    cached = st.session_state.get("import_draft")
    if cached and cached[0] == file_id:
        return cached[1]
    draft = ctx.app.read_file(ctx.actor, data, name)
    st.session_state["import_draft"] = (file_id, draft)
    return draft


def _map_columns(draft: ImportDraft) -> ColumnMapping:
    columns = draft.table.columns
    mapping: ColumnMapping = {}
    required = [spec for spec in FIELDS if spec.required or spec.name in ("state", "equipment")]
    optional = [spec for spec in FIELDS if spec not in required]

    def choose(spec, box) -> None:
        options = [None, *columns]
        suggestion = draft.suggested_mapping.get(spec.name)
        chosen = box.selectbox(
            f"{spec.label}{' *' if spec.required else ''}",
            options,
            index=options.index(suggestion) if suggestion in options else 0,
            format_func=lambda item: "Not in the file" if item is None else item,
            help=spec.help,
            key=f"map_{draft.table.sha256[:12]}_{spec.name}",
        )
        if chosen is not None:
            mapping[spec.name] = chosen

    for spec, box in zip(required, st.columns(len(required)), strict=True):
        choose(spec, box)
    with st.expander("Optional columns"):
        for start in range(0, len(optional), 4):
            row = optional[start : start + 4]
            for spec, box in zip(row, st.columns(4), strict=False):
                choose(spec, box)
    sample = pd.DataFrame([row.values for row in draft.table.rows[:5]])
    st.caption("First rows of the file")
    st.dataframe(sample, hide_index=True)
    return mapping


def _choose_options(
    ctx: Context, draft: ImportDraft, mapping: ColumnMapping
) -> tuple[ImportOptions | None, str]:
    zone_box, order_box, source_box, name_box = st.columns(4)
    zones = sorted(available_timezones())
    zone = zone_box.selectbox(
        "Timezone of the log",
        zones,
        index=zones.index(ctx.display.timezone),
        help="Used for times without their own UTC offset.",
    )
    order = order_box.selectbox(
        "Date order",
        list(DateOrder),
        format_func=lambda item: {
            "AUTO": "Detect",
            "DAY_FIRST": "Day first (31/12/2026)",
            "MONTH_FIRST": "Month first (12/31/2026)",
        }[item],
    )
    existing = [s.name for s in ctx.app.data_sources() if s.origin is DataOrigin.IMPORTED]
    target = source_box.selectbox(
        "Store in",
        [*existing, _NEW],
        help="Files from the same system belong together. Simulated data is kept separate.",
    )
    source = target
    if target == _NEW:
        source = name_box.text_input("Name of the new data source", "Plant log", max_chars=120)
    priorities = _map_values(draft, mapping, "priority", "Priorities in the file", list(Priority))
    states = _map_values(draft, mapping, "state", "States in the file", list(AlarmAction))
    if not source.strip():
        st.warning("Name the data source.")
        return None, source
    options = ImportOptions(
        timezone=zone, date_order=order, priority_map=priorities, state_map=states
    )
    return options, source


def _map_values(
    draft: ImportDraft, mapping: ColumnMapping, name: str, title: str, targets: list
) -> dict:
    """Ask what the file's own priority or state names mean, when they are not known."""
    from otpulse.ingestion.schema import NUMERIC_PRIORITIES, PRIORITY_SYNONYMS, STATE_SYNONYMS

    column = mapping.get(name)
    if column is None:
        return {}
    known = (
        PRIORITY_SYNONYMS.keys() | NUMERIC_PRIORITIES.keys()
        if name == "priority"
        else STATE_SYNONYMS.keys()
    )
    values = {row.values.get(column, "").strip() for row in draft.table.rows}
    unknown = sorted(value for value in values if value and value.lower() not in known)
    if not unknown:
        return {}
    chosen = {}
    st.caption(f"{title} that OTPulse does not know. Rows left unmapped are rejected and listed.")
    for value, box in zip(unknown[:12], st.columns(min(len(unknown), 4)) * 3, strict=False):
        target = box.selectbox(
            f'"{value[:40]}" means',
            [None, *targets],
            format_func=lambda item: "Reject" if item is None else item.value.capitalize(),
            key=f"value_{draft.table.sha256[:12]}_{name}_{value[:60]}",
        )
        if target is not None:
            chosen[value] = target
    return chosen


def _show_preview(ctx: Context, preview: ImportPreview) -> None:
    normalized = preview.normalized
    if preview.previous_import:
        st.warning(
            f"This exact file was already imported on {ctx.local(preview.previous_import)}. "
            "Records that are already stored are skipped."
        )
    warnings = sum(item.severity is IssueSeverity.WARNING for item in normalized.issues)
    facts(
        [
            ("Rows in the file", f"{normalized.total_rows:,}"),
            ("Rows accepted", f"{normalized.accepted_rows:,}"),
            ("Rows rejected", f"{normalized.rejected_rows:,}"),
            ("Repeated in the file", f"{normalized.duplicate_records:,}"),
            ("Already stored", f"{preview.already_stored:,}"),
            ("Warnings", f"{warnings:,}"),
        ]
    )
    if normalized.issues:
        _issue_tables(
            ctx,
            [
                (item.severity, item.code, item.field, item.row_number, item.message,
                 item.raw_record)
                for item in normalized.issues
            ],
            "preview",
        )  # fmt: skip
    if normalized.records:
        st.caption("First records as they will be stored")
        rows = normalized.records[:100]
        frame = pd.DataFrame(
            {
                "Time": ctx.local_column(
                    pd.Series(pd.to_datetime([r.occurred_at for r in rows], utc=True))
                ),
                "Tag": [r.tag for r in rows],
                "Condition": [r.condition for r in rows],
                "Action": [r.action.value.capitalize() for r in rows],
                "Priority": [priority_label(r.priority.value) for r in rows],
                "Equipment": [r.equipment for r in rows],
                "Area": [r.area for r in rows],
                "Description": [r.message for r in rows],
            }
        )
        data_table(
            ctx,
            frame,
            "preview_rows",
            config={"Time": TIME_COLUMN},
            priority_column="Priority",
            height=260,
        )


def _issue_tables(ctx: Context, issues: list[tuple], key: str) -> None:
    """A count per reason, then the affected rows with their original content."""
    frame = pd.DataFrame(issues, columns=["severity", "code", "field", "row", "message", "raw"])
    summary = (
        frame.groupby(["severity", "code"], sort=False)
        .agg(rows=("code", "size"), example=("message", "first"))
        .reset_index()
    )
    st.caption("Problems by reason")
    data_table(
        ctx,
        pd.DataFrame(
            {
                "Kind": summary["severity"].map(
                    {"ERROR": "Rejected", "WARNING": "Warning", "DUPLICATE": "Duplicate"}
                ),
                "Reason": summary["code"].str.replace("_", " ").str.capitalize(),
                "Count": summary["rows"],
                "Example": summary["example"],
            }
        ),
        f"{key}_summary",
        config={"Example": st.column_config.TextColumn(width="large")},
    )
    with st.expander(f"All {len(frame):,} entries with the original rows"):
        data_table(
            ctx,
            pd.DataFrame(
                {
                    "Row": frame["row"],
                    "Field": frame["field"],
                    "Problem": frame["message"],
                    "Original row": frame["raw"].map(
                        lambda raw: " | ".join(map(str, raw.values())) if raw else ""
                    ),
                }
            ),
            f"{key}_rows",
            height=300,
        )


def _commit(
    ctx: Context, draft: ImportDraft, mapping: ColumnMapping, options: ImportOptions, source: str
) -> None:
    try:
        with st.spinner("Storing and analysing"):
            job = ctx.app.import_file(ctx.actor, draft, mapping, options, source)
    except OTPulseError as error:
        st.error(str(error))
        return
    st.session_state[_RESULT] = (
        f"{import_ref(job.id)}: {job.accepted_records:,} records stored in {source}, "
        f"{job.events_created:,} alarm events created, {job.rejected_rows:,} rows rejected."
    )
    st.session_state[NEXT_SOURCE] = job.data_source_id
    st.session_state[_UPLOADER] += 1
    st.session_state.pop("import_draft", None)
    st.rerun()


def _history(ctx: Context) -> None:
    jobs = ctx.app.import_history()
    if not jobs:
        empty("No imports yet", "Imported files and simulation runs are listed here.")
        return
    with panel("history", "Import history", "Select a row to see its problems"):
        row = data_table(
            ctx,
            pd.DataFrame([_job_row(ctx, job) for job in jobs]),
            "import_history",
            height=360,
            select=True,
            alt="Import jobs, newest first",
        )
    if row is None:
        return
    job = jobs[row]
    with panel("job", f"{import_ref(job.id)}  {job.file_name or job.kind.value.capitalize()}"):
        state = {
            ImportStatus.COMPLETED: status_dot("ok", "Completed"),
            ImportStatus.COMPLETED_WITH_ISSUES: status_dot("warn", "Completed with issues"),
            ImportStatus.FAILED: status_dot("bad", "Failed"),
        }[job.status]
        facts(
            [
                ("Status", state),
                ("Data source", job.data_source.name),
                ("First record", ctx.local(job.first_record_at)),
                ("Last record", ctx.local(job.last_record_at)),
                ("Imported by", job.username or "–"),
                ("File fingerprint (SHA-256)", (job.file_sha256 or "–")[:16]),
            ]
        )
        if job.error_message:
            st.error(job.error_message)
        issues = ctx.app.import_issues(job.id)
        if issues:
            _issue_tables(
                ctx,
                [(i.severity, i.code, i.field, i.row_number, i.message, i.raw_record)
                 for i in issues],
                f"job_{job.id}",
            )  # fmt: skip
        else:
            note("Every row was accepted.")


def _job_row(ctx: Context, job: ImportJob) -> dict[str, object]:
    kind = {
        ImportKind.FILE: "File",
        ImportKind.SIMULATION: "Simulation",
        ImportKind.OPCUA: "OPC UA",
    }
    return {
        "Import": import_ref(job.id),
        "Started": ctx.local(job.started_at),
        "Kind": kind[job.kind],
        "File": job.file_name or "–",
        "Data source": job.data_source.name,
        "Status": job.status.value.replace("_", " ").capitalize(),
        "Records": job.accepted_records,
        "Rejected": job.rejected_rows,
        "Duplicates": job.duplicate_records,
        "Alarm events": job.events_created,
    }
