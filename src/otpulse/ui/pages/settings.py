"""Settings: thresholds, rules, users, display, database, simulator and OPC UA."""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Any
from zoneinfo import available_timezones

import pandas as pd
import streamlit as st
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

from otpulse.correlation.params import CorrelationParams
from otpulse.db.models import ThresholdRule
from otpulse.detection.params import DetectionParams
from otpulse.domain.enums import DataOrigin, Priority, Role, ThresholdMetric
from otpulse.errors import OTPulseError
from otpulse.security.permissions import ROLE_PERMISSIONS, Permission
from otpulse.simulator.scenarios import SCENARIOS
from otpulse.simulator.service import MAX_SPEED, MIN_SPEED
from otpulse.system.settings import DisplaySettings, OpcUaSettings, SimulatorSettings
from otpulse.ui.components.parts import empty, facts, note, panel, status_dot
from otpulse.ui.components.tables import data_table, priority_label
from otpulse.ui.context import NEXT_SOURCE, Context
from otpulse.ui.shell import simulation_controls


def render(ctx: Context) -> None:
    sections: list[tuple[str, Callable[[Context], None]]] = [
        ("Detection", _detection),
        ("Threshold rules", _rules),
        ("Correlation", _correlation),
        ("Simulator", _simulator),
        ("Display", _display),
        ("Database", _database),
        ("OPC UA", _opcua),
    ]
    if ctx.can(Permission.MANAGE_USERS):
        sections += [("Users", _users), ("Audit trail", _audit)]
    for tab, (_, draw) in zip(st.tabs([name for name, _ in sections]), sections, strict=True):
        with tab:
            draw(ctx)


def _attempt(action: Callable[[], Any], done: str) -> bool:
    """Run an action, report the outcome, and redraw when it worked."""
    try:
        action()
    except OTPulseError as error:
        st.error(str(error))
        return False
    st.toast(done)
    st.rerun()
    return True


# --- forms generated from settings models -------------------------------------------------


def _limits(info: FieldInfo) -> tuple[Any, Any]:
    low = high = None
    for item in info.metadata:
        low = getattr(item, "ge", getattr(item, "gt", low))
        high = getattr(item, "le", getattr(item, "lt", high))
    return low, high


def _field(name: str, info: FieldInfo, value: Any, key: str, disabled: bool) -> Any:
    """The right input for one setting, with the model's own label, help and limits."""
    label, shared = info.title or name, {"help": info.description, "key": key, "disabled": disabled}
    if isinstance(value, bool):
        return st.toggle(label, value, **shared)
    if isinstance(value, StrEnum):
        choices = list(type(value))
        return st.selectbox(
            label,
            choices,
            index=choices.index(value),
            format_func=lambda item: item.value.capitalize(),
            **shared,
        )
    if isinstance(value, int | float):
        kind = type(value)
        low, high = _limits(info)
        return st.number_input(
            label,
            min_value=None if low is None else kind(low),
            max_value=None if high is None else kind(high),
            value=value,
            step=kind(1) if kind is int or value >= 2 else 0.05,
            **shared,
        )
    if isinstance(value, tuple):
        text = st.text_area(label, "\n".join(value), **shared)
        return tuple(line.strip() for line in text.splitlines() if line.strip())
    if name == "timezone":
        zones = sorted(available_timezones())
        return st.selectbox(label, zones, index=zones.index(value), **shared)
    return st.text_input(label, value, **shared)


def _inputs(model: BaseModel, key: str, disabled: bool, columns: int = 3) -> dict[str, Any]:
    values = {}
    boxes: list[Any] = []
    for name, info in type(model).model_fields.items():
        if not boxes:
            boxes = list(st.columns(columns))
        with boxes.pop(0):
            values[name] = _field(name, info, getattr(model, name), f"{key}_{name}", disabled)
    return values


def _build[M: BaseModel](model: type[M], values: dict[str, Any]) -> M | None:
    try:
        return model.model_validate(values)
    except ValidationError as error:
        for item in error.errors():
            st.error(item["msg"].removeprefix("Value error, "))
        return None


def _settings_form(
    ctx: Context, model: type[BaseModel], permission: Permission, columns: int = 3
) -> None:
    current = ctx.app.settings(model)
    allowed = ctx.can(permission)
    with st.form(f"settings_{model.__name__}", border=False):
        values = _inputs(current, model.__name__, not allowed, columns)
        if st.form_submit_button("Save", type="primary", disabled=not allowed):
            new = _build(model, values)
            if new is not None:
                _attempt(lambda: ctx.app.save_settings(ctx.actor, new), "Saved")
    if not allowed:
        note("Your role can view these settings but not change them.")


# --- detection ----------------------------------------------------------------------------

_DETECTORS = {
    "flood": "Alarm flood",
    "chattering": "Chattering alarm",
    "standing": "Standing alarm",
    "repeated": "Repeated alarm",
    "burst": "Alarm burst",
}


def _save_and_analyse(ctx: Context, value: BaseModel) -> None:
    def action() -> None:
        ctx.app.save_settings(ctx.actor, value)
        if ctx.snapshot is not None:
            ctx.app.analyse(ctx.actor, ctx.snapshot.source_id)

    with st.spinner("Saving and analysing"):
        _attempt(action, "Saved and applied to the selected data source")


def _detection(ctx: Context) -> None:
    current = ctx.app.settings(DetectionParams)
    allowed = ctx.can(Permission.EDIT_THRESHOLDS)
    note(
        "Defaults are common rules of thumb, not compliance limits. Tune them to your plant. "
        "Saving applies them to the selected data source; run the analysis again for others."
    )
    with st.form("detection", border=False):
        values = {}
        for name, title in _DETECTORS.items():
            model = getattr(current, name)
            with panel(f"params_{name}", title, (type(model).__doc__ or "").strip()):
                values[name] = _inputs(model, f"detect_{name}", not allowed, 5)
        if st.form_submit_button("Save and apply", type="primary", disabled=not allowed):
            new = _build(DetectionParams, values)
            if new is not None:
                _save_and_analyse(ctx, new)


def _correlation(ctx: Context) -> None:
    allowed = ctx.can(Permission.EDIT_THRESHOLDS)
    with panel("params_correlation", "Event correlation"):
        note(
            "Strength = closeness in time, shared equipment or area, and recurrence, each between "
            "0 and 1, multiplied by its weight and added up. The weights must add up to 1."
        )
        with st.form("correlation", border=False):
            values = _inputs(ctx.app.settings(CorrelationParams), "correlate", not allowed, 4)
            if st.form_submit_button("Save and apply", type="primary", disabled=not allowed):
                new = _build(CorrelationParams, values)
                if new is not None:
                    _save_and_analyse(ctx, new)


# --- rules --------------------------------------------------------------------------------


def _rules(ctx: Context) -> None:
    rules = ctx.app.rules()
    allowed = ctx.can(Permission.EDIT_THRESHOLDS)
    with panel("rules", "Threshold rules", "Select a rule to edit it" if allowed else ""):
        if rules:
            frame = pd.DataFrame(
                {
                    "Rule": [item.name for item in rules],
                    "Measures": [item.metric.label for item in rules],
                    "Limit": [item.threshold for item in rules],
                    "Window (min)": [item.window_minutes for item in rules],
                    "Applies to": [_rule_scope(item) for item in rules],
                    "Severity": [priority_label(item.severity.value) for item in rules],
                    "Enabled": [item.enabled for item in rules],
                }
            )
            row = data_table(
                ctx, frame, "rules", priority_column="Severity", select=True, alt="Threshold rules"
            )
        else:
            row = None
            empty("No rules", "Add one to watch for a limit that matters on your plant.")
    if not allowed:
        return
    rule = rules[row] if row is not None else None
    with panel("rule_edit", f"Edit {rule.name}" if rule else "Add a rule"):
        _rule_form(ctx, rule)


def _rule_scope(rule: ThresholdRule) -> str:
    parts = [
        f"{rule.priority.label} alarms" if rule.priority else "",
        f"area {rule.area}" if rule.area else "",
        f"equipment {rule.equipment}" if rule.equipment else "",
        f'tags containing "{rule.tag_contains}"' if rule.tag_contains else "",
    ]
    return ", ".join(part for part in parts if part) or "All alarms"


def _rule_form(ctx: Context, rule: ThresholdRule | None) -> None:
    key = f"rule_{rule.id if rule else 'new'}"
    metrics, priorities = list(ThresholdMetric), [None, *Priority]

    def any_label(item: Priority | None) -> str:
        return "Any" if item is None else item.label

    with st.form(key, border=False):
        a, b, c, d = st.columns([2, 2, 1, 1])
        name = a.text_input("Name", rule.name if rule else "", max_chars=120)
        metric = b.selectbox(
            "Measures",
            metrics,
            index=metrics.index(rule.metric) if rule else 0,
            format_func=lambda item: item.label,
        )
        threshold = c.number_input(
            "Limit", min_value=0.1, value=float(rule.threshold) if rule else 5.0, step=1.0
        )
        window = d.number_input(
            "Window (min)",
            min_value=0.1,
            max_value=10_080.0,
            value=float(rule.window_minutes or 10) if rule else 10.0,
            help="Used only when counting alarms within a time window.",
        )
        e, f, g, h, i = st.columns(5)
        priority = e.selectbox(
            "Only priority",
            priorities,
            index=priorities.index(rule.priority) if rule else 0,
            format_func=any_label,
        )
        area = f.text_input("Only area", (rule.area or "") if rule else "", placeholder="Any")
        equipment = g.text_input(
            "Only equipment", (rule.equipment or "") if rule else "", placeholder="Any"
        )
        tag = h.text_input(
            "Only tags containing", (rule.tag_contains or "") if rule else "", placeholder="Any"
        )
        severity = i.selectbox(
            "Severity of the finding",
            list(Priority),
            index=list(Priority).index(rule.severity) if rule else 1,
            format_func=lambda item: item.label,
        )
        enabled = st.toggle("Enabled", rule.enabled if rule else True)
        if st.form_submit_button("Save rule", type="primary"):
            new = ThresholdRule(
                id=rule.id if rule else None,
                name=name,
                metric=metric,
                threshold=threshold,
                window_minutes=window,
                priority=priority,
                area=area,
                equipment=equipment,
                tag_contains=tag,
                severity=severity,
                enabled=enabled,
            )
            if not name.strip():
                st.error("Name the rule.")
            else:
                _attempt(
                    lambda: ctx.app.save_rule(ctx.actor, new),
                    "Rule saved. Run the analysis again to apply it.",
                )
    if rule and st.button("Delete rule", key=f"{key}_delete", icon=":material/delete:"):
        _attempt(lambda: ctx.app.delete_rule(ctx.actor, rule.id), "Rule deleted")


# --- simulator ----------------------------------------------------------------------------


def _simulator(ctx: Context) -> None:
    defaults = ctx.app.settings(SimulatorSettings)
    if not ctx.can(Permission.RUN_SIMULATION):
        empty("Your role cannot run simulations", "Ask an engineer or administrator.")
        return
    _live_run(ctx)
    with panel("simulate", "Run a scenario"):
        note(
            "Simulated data is stored as its own data source and always labelled as simulated. "
            "The same scenario and seed always produce the same events."
        )
        a, b, c = st.columns([2, 1, 1])
        key = a.selectbox(
            "Scenario",
            list(SCENARIOS),
            index=list(SCENARIOS).index("plant_week"),
            format_func=lambda item: SCENARIOS[item].name,
        )
        seed = b.number_input("Seed", 0, 2**31 - 1, defaults.default_seed)
        speed = c.number_input(
            "Live speed",
            MIN_SPEED,
            MAX_SPEED,
            float(defaults.default_speed),
            help="Simulated seconds per real second.",
        )
        scenario = SCENARIOS[key]
        minutes = max(1, round(scenario.hours * 60 / speed))
        note(
            f"{scenario.description} {scenario.hours:g} hours of plant time, about "
            f"{minutes:,} {'minute' if minutes == 1 else 'minutes'} live at this speed."
        )
        active = ctx.app.simulator.status().state.is_active
        with st.container(horizontal=True):
            if st.button("Run at once", type="primary", icon=":material/bolt:"):

                def at_once() -> None:
                    st.session_state[NEXT_SOURCE] = ctx.app.simulate_instantly(
                        ctx.actor, key, int(seed)
                    )

                with st.spinner("Simulating"):
                    _attempt(at_once, "Simulation stored and selected")
            if st.button("Start live", icon=":material/play_arrow:", disabled=active):

                def live() -> None:
                    st.session_state[NEXT_SOURCE] = ctx.app.start_simulation(
                        ctx.actor, key, int(seed), speed
                    )

                _attempt(live, "Simulation started")
    with panel("simulator_defaults", "Simulator defaults"):
        _settings_form(ctx, SimulatorSettings, Permission.RUN_SIMULATION)


def _live_run(ctx: Context) -> None:
    @st.fragment(run_every=1.0 if ctx.app.simulator.status().state.is_active else None)
    def progress() -> None:
        run = ctx.app.simulator.status()
        if run.source_id is None:
            return
        with panel("live_run", f"Live run: {run.scenario}"):
            st.progress(min(run.progress, 1.0))
            facts(
                [
                    ("State", run.state.value.capitalize()),
                    ("Plant time", ctx.local(run.plant_time)),
                    ("Records written", f"{run.records_written:,} of {run.records_total:,}"),
                    ("Speed", f"{run.speed:g}×"),
                    ("Seed", str(run.seed)),
                ]
            )
            if run.error:
                st.error(run.error)
            if run.state.is_active:
                controls, speed_box, _ = st.columns([2, 1.4, 2], vertical_alignment="bottom")
                with controls:
                    simulation_controls(ctx.app, ctx.actor, "settings")
                speed = speed_box.number_input(
                    "Change speed", MIN_SPEED, MAX_SPEED, float(run.speed), key="live_speed"
                )
                if speed != run.speed:
                    try:
                        ctx.app.set_simulation_speed(ctx.actor, speed)
                    except OTPulseError as error:
                        st.warning(str(error))

    progress()


# --- display, database, OPC UA ------------------------------------------------------------


def _display(ctx: Context) -> None:
    with panel("display", "Display", "Applies to every user"):
        _settings_form(ctx, DisplaySettings, Permission.MANAGE_SYSTEM)


def _database(ctx: Context) -> None:
    health = ctx.app.health()
    allowed = ctx.can(Permission.MANAGE_SYSTEM)
    with panel("database", "Database"):
        path = ctx.app.database.sqlite_path
        size = f"{health.database_bytes / 1_048_576:.1f} MB" if health.database_bytes else "–"
        facts(
            [
                (
                    "Status",
                    status_dot("ok", "Connected")
                    if health.database_ok
                    else status_dot("bad", health.database_detail),
                ),
                ("Engine", health.database_detail),
                ("Size", size),
                ("Schema version", health.schema_revision or "–"),
                ("Location", str(path) if path and allowed else "Visible to administrators"),
            ]
        )
    with panel("backups", "Backups"):
        backups = ctx.app.backups()
        if st.button("Back up now", icon=":material/save:", disabled=not allowed):
            _attempt(lambda: ctx.app.create_backup(ctx.actor), "Backup written and verified")
        if backups and allowed:
            data_table(
                ctx,
                pd.DataFrame(
                    {
                        "File": [item.name for item in backups],
                        "Size (MB)": [
                            round(item.stat().st_size / 1_048_576, 2) for item in backups
                        ],
                    }
                ),
                "backups",
            )
        note("To restore, stop OTPulse and run: python -m otpulse restore <file>")
    with panel("sources", "Data sources"):
        _sources(ctx)


def _sources(ctx: Context) -> None:
    sources = ctx.app.data_sources()
    if not sources:
        empty("No data sources", "They appear here after an import or a simulation.")
        return
    frame = pd.DataFrame(
        {
            "Name": [item.name for item in sources],
            "Origin": [item.origin.label for item in sources],
            "Data until": [ctx.local(item.horizon) for item in sources],
            "Created": [ctx.local(item.created_at) for item in sources],
        }
    )
    row = data_table(ctx, frame, "sources", select=True, alt="Data sources")
    if row is None:
        note("Select a data source to delete it.")
        return
    source = sources[row]
    simulated = source.origin is DataOrigin.SIMULATED
    if not ctx.can(Permission.RUN_SIMULATION if simulated else Permission.MANAGE_SYSTEM):
        note("Your role cannot delete this data source.")
        return
    st.warning(
        f"Deleting {source.name} removes its alarms, imports and results. This cannot be undone. "
        "Back up first if you may need them."
    )
    typed = st.text_input("Type the name of the data source to confirm", key=f"del_{source.id}")
    if st.button("Delete permanently", icon=":material/delete:", disabled=typed != source.name):
        _attempt(lambda: ctx.app.delete_source(ctx.actor, source.id), f"{source.name} deleted")


def _opcua(ctx: Context) -> None:
    status = ctx.app.opcua_status()
    state = {"REACHABLE": "ok", "FAILED": "bad"}.get(status.state, "off")
    allowed = ctx.can(Permission.MANAGE_SYSTEM)
    with panel("opcua", "OPC UA", "Optional, read-only"):
        facts(
            [
                ("Status", status_dot(state, status.state.label)),
                ("Detail", status.detail or "–"),
                ("Last attempt", ctx.local(status.checked_at)),
            ]
        )
        note(
            "OTPulse only reads the nodes listed here, from the one server you enter, and only "
            "when someone presses a button. It never writes, never sends commands and never "
            "searches the network. Only unencrypted connections are supported, so use it on an "
            "isolated network or with a test server."
        )
        _settings_form(ctx, OpcUaSettings, Permission.MANAGE_SYSTEM, 2)
        enabled = status.state not in ("DISABLED", "NOT_INSTALLED") and allowed
        with st.container(horizontal=True):
            if st.button("Test connection", icon=":material/lan:", disabled=not enabled):
                with st.spinner("Connecting"):
                    _attempt(lambda: ctx.app.test_opcua(ctx.actor), "The server answered")
            if st.button("Read nodes once", icon=":material/download:", disabled=not enabled):
                with st.spinner("Reading"):
                    _attempt(lambda: ctx.app.read_opcua(ctx.actor), "Nodes read")


# --- users and audit ----------------------------------------------------------------------


def _users(ctx: Context) -> None:
    users = ctx.app.auth.list_users()
    sessions = ctx.app.auth.active_sessions()
    with panel("users", "Users", "Select a user to change the account"):
        open_sessions = pd.Series([item.user_id for item in sessions]).value_counts()
        frame = pd.DataFrame(
            {
                "Username": [item.username for item in users],
                "Name": [item.display_name for item in users],
                "Role": [item.role.label for item in users],
                "Active": [item.is_active for item in users],
                "Last sign-in": [ctx.local(item.last_login_at) for item in users],
                "Open sessions": [int(open_sessions.get(item.id, 0)) for item in users],
            }
        )
        row = data_table(ctx, frame, "users", select=True, alt="User accounts")
    if row is not None:
        _edit_user(ctx, users[row])
    with panel("user_new", "Add a user"), st.form("new_user", border=False, clear_on_submit=False):
        a, b, c, d = st.columns(4)
        username = a.text_input("Username", max_chars=64)
        display_name = b.text_input("Name", max_chars=120)
        role = c.selectbox("Role", list(Role), index=2, format_func=lambda item: item.label)
        password = d.text_input(
            "Temporary password",
            type="password",
            help="12 characters or more. The user must replace it at the first sign-in.",
        )
        if st.form_submit_button("Add user", type="primary"):
            _attempt(
                lambda: ctx.app.create_user(ctx.actor, username, display_name, role, password),
                f"{username} added",
            )
    with panel("roles", "What each role can do"):
        table = pd.DataFrame(
            {
                "Permission": [item.label for item in Permission],
                **{
                    role.label: [item in ROLE_PERMISSIONS[role] for item in Permission]
                    for role in reversed(Role)
                },
            }
        )
        data_table(ctx, table, "role_table")


def _edit_user(ctx: Context, user: Any) -> None:
    with panel("user_edit", f"Change {user.username}"):
        with st.form(f"user_{user.id}", border=False):
            a, b = st.columns(2)
            role = a.selectbox(
                "Role",
                list(Role),
                index=list(Role).index(user.role),
                format_func=lambda item: item.label,
            )
            active = b.toggle("Account active", user.is_active)
            if st.form_submit_button("Save"):
                _attempt(
                    lambda: ctx.app.update_user(ctx.actor, user.id, role, active),
                    "Saved. Open sessions of this user have ended if anything changed.",
                )
        with st.form(f"reset_{user.id}", border=False):
            password = st.text_input("New temporary password", type="password")
            if st.form_submit_button("Reset password"):
                _attempt(
                    lambda: ctx.app.reset_password(ctx.actor, user.id, password), "Password reset"
                )
        if st.button("End all sessions", key=f"end_{user.id}", icon=":material/logout:"):
            _attempt(lambda: ctx.app.end_sessions(ctx.actor, user.id), "Sessions ended")


def _audit(ctx: Context) -> None:
    with panel("audit", "Audit trail", "Newest first. Entries cannot be changed here."):
        kinds = {
            "Everything": "", "Sign-in and sessions": "session.", "Users": "user.",
            "Data": "data.", "Analysis": "analysis.", "Simulation": "simulation.",
            "Settings": "settings.", "Rules": "rule.", "Reports": "report.",
            "System": "system.", "OPC UA": "opcua.",
        }  # fmt: skip
        kind = st.selectbox("Show", list(kinds))
        entries = ctx.app.audit_trail(ctx.actor, action=kinds[kind])
        if not entries:
            empty("No entries", "Nothing of this kind has been recorded.")
            return
        frame = pd.DataFrame(
            {
                "Time": [ctx.local(item.occurred_at) for item in entries],
                "User": [item.username or "–" for item in entries],
                "Action": [item.action for item in entries],
                "Target": [item.target or "–" for item in entries],
                "Outcome": ["Done" if item.succeeded else "Refused or failed" for item in entries],
                "Details": [
                    ", ".join(f"{key}: {value}" for key, value in (item.details or {}).items())
                    for item in entries
                ],
            }
        )
        data_table(
            ctx,
            frame,
            "audit",
            config={"Details": st.column_config.TextColumn(width="large")},
            height=520,
            alt="Audit trail",
        )
