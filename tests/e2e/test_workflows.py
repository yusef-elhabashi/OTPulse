"""What people do with the application: import, simulate, tune, administer, restart."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from otpulse import cli
from tests.e2e.live_app import (
    PASSWORD,
    choose,
    open_tab,
    prepare_home,
    press,
    serve,
    settle,
    sign_in,
    visit,
)

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("workflows")
    prepare_home(folder, scenario="normal")
    return folder


@pytest.fixture(scope="module")
def live(home: Path) -> Iterator[str]:
    with serve(home) as url:
        yield url


@pytest.fixture
def sql(home: Path) -> Callable[..., Any]:
    def ask(query: str, *values: object) -> Any:
        with closing(sqlite3.connect(home / "data" / "otpulse.db")) as connection:
            return connection.execute(query, values).fetchone()[0]

    return ask


def upload(page: Page, name: str, content: bytes) -> None:
    visit(page, "Data Imports")
    page.locator('input[type="file"]').set_input_files(
        {"name": name, "mimeType": "application/octet-stream", "buffer": content}
    )
    page.get_by_text(name).first.wait_for()
    settle(page)


def test_a_log_is_imported_once(signed_in, sql, tmp_path: Path) -> None:
    sample = tmp_path / "pump_failure.csv"
    cli.main(["sample", "pump_failure", str(sample)])
    lines = len(sample.read_text(encoding="utf-8").splitlines()) - 1
    page = signed_in("engineer")
    upload(page, sample.name, sample.read_bytes())
    name = page.get_by_role("textbox", name="Name of the new data source")
    name.fill("Pump station log")
    name.press("Enter")
    settle(page)
    before = sql("SELECT count(*) FROM alarm_events")
    press(page, f"Store {lines} records")
    page.get_by_text(f"{lines} records stored in Pump station log").wait_for()
    stored = sql(
        "SELECT count(*) FROM alarm_events e JOIN data_sources s ON s.id = e.data_source_id "
        "WHERE s.name = 'Pump station log'"
    )
    assert stored == sql("SELECT count(*) FROM alarm_events") - before > 0
    visit(page, "Alarm Center")  # the new source is selected
    assert page.get_by_role("heading", name=f"{stored} alarm events").is_visible()
    assert page.get_by_text("Imported data").first.is_visible()

    upload(page, sample.name, sample.read_bytes())
    assert page.get_by_text("This exact file was already imported").is_visible()
    choose(page, "Store in", "Pump station log")
    assert page.get_by_text("There is nothing new to store.").is_visible()
    open_tab(page, "Import history")
    assert page.get_by_role("region", name="Import jobs, newest first").is_visible()


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("empty.csv", b"", "empty"),
        ("broken.xlsx", b"this is not a workbook", "xlsx"),
        ("broken.json", b'[{"Tag": "A"', "JSON"),
    ],
)
def test_unusable_files_are_refused_with_a_reason(signed_in, name, content, message) -> None:
    page = signed_in("engineer")
    upload(page, name, content)
    alert = page.locator('[data-testid="stAlertContentError"]')
    assert message.lower() in alert.inner_text().lower()
    assert page.get_by_role("button", name="Store").count() == 0


def test_bad_rows_are_shown_before_anything_is_stored(signed_in, sql) -> None:
    content = (
        b"Timestamp,Tag,Equipment,Area,Priority,State\n"
        b"2026-01-05T08:00:00Z,P-101.VIB,P-101,Intake,High,ACTIVE\n"
        b"not a time,P-101.VIB,P-101,Intake,High,ACTIVE\n"
        b"2026-01-05T08:01:00Z,,P-101,Intake,High,ACTIVE\n"
    )
    before = sql("SELECT count(*) FROM alarm_events")
    page = signed_in("engineer")
    upload(page, "mixed.csv", content)
    rejected = page.locator(".op-facts div", has=page.get_by_text("Rows rejected", exact=True))
    assert rejected.locator("dd").inner_text() == "2"
    assert page.get_by_role("button", name="Store 1 records").is_visible()
    assert sql("SELECT count(*) FROM alarm_events") == before


def test_a_scenario_runs_at_once_and_live(signed_in, sql) -> None:
    page = signed_in("engineer")
    visit(page, "Settings")
    open_tab(page, "Simulator")
    choose(page, "Scenario", "Chattering")
    press(page, "Run at once")
    visit(page, "Intelligence Center")
    latest = sql("SELECT max(id) FROM data_sources")
    found = sql(
        "SELECT count(*) FROM detection_results WHERE algorithm = 'CHATTERING' "
        "AND data_source_id = ?", latest,
    )  # fmt: skip
    assert found > 0
    open_tab(page, f"Chattering ({found})")
    assert page.get_by_text("Simulated data").first.is_visible()

    visit(page, "Settings")
    open_tab(page, "Simulator")
    choose(page, "Scenario", "Alarm flood")
    speed = page.get_by_role("spinbutton", name="Live speed")
    speed.fill("600")
    speed.press("Tab")
    settle(page)
    page.get_by_role("button", name="Start live").click()
    page.get_by_text("Simulation running").first.wait_for()
    page.get_by_role("button", name="Pause").last.click()
    page.get_by_text("Simulation paused").first.wait_for()
    assert page.get_by_role("tab", name="Simulator").get_attribute("aria-selected") == "true"
    page.get_by_role("button", name="Resume").last.click()
    page.get_by_text("Simulation running").first.wait_for()
    visit(page, "Overview")  # it follows the running simulation without any click
    total = page.locator(".op-kpi .value").first
    total.wait_for()  # "Waiting for the first alarm" until then
    seen = total.inner_text()
    page.wait_for_function(
        "seen => document.querySelector('.op-kpi .value')?.innerText !== seen", arg=seen
    )
    page.get_by_role("button", name="engineer").click()
    page.get_by_role("button", name="Stop").last.click()
    page.get_by_text("Simulation running").first.wait_for(state="hidden")
    visit(page, "Settings")
    open_tab(page, "Simulator")
    assert page.get_by_role("button", name="Start live").is_enabled()
    assert page.get_by_text("Stopped", exact=True).is_visible()
    assert page.locator('[data-testid="stAlertContentError"]').count() == 0


def test_a_changed_threshold_changes_the_result(signed_in, sql) -> None:
    page = signed_in("engineer")
    visit(page, "Settings")
    start = page.get_by_role("spinbutton", name="Start at (alarms)")
    start.fill("500")
    start.press("Tab")
    press(page, "Save and apply")
    visit(page, "Intelligence Center")
    page.get_by_role("tab", name="Alarm floods (0)").wait_for()
    assert page.get_by_text("A flood starts when 500 alarms").is_visible()
    visit(page, "Settings")
    start.fill("10")
    start.press("Tab")
    press(page, "Save and apply")
    assert sql("SELECT count(*) FROM audit_logs WHERE action LIKE 'settings.%'") >= 2


def test_a_viewer_can_look_but_not_change(signed_in) -> None:
    page = signed_in("viewer")
    visit(page, "Data Imports")
    assert page.get_by_text("Your role cannot import data").is_visible()
    visit(page, "Intelligence Center")
    assert page.get_by_role("button", name="Run analysis again").count() == 0
    visit(page, "Settings")
    assert page.get_by_role("tab", name="Users").count() == 0
    assert page.get_by_role("tab", name="Audit trail").count() == 0
    assert page.get_by_role("button", name="Save and apply").first.is_disabled()
    assert page.get_by_role("spinbutton", name="Start at (alarms)").is_disabled()
    open_tab(page, "Simulator")
    assert page.get_by_text("Your role cannot run simulations").is_visible()


def test_an_administrator_manages_users_backups_and_audit(signed_in, home: Path) -> None:
    page = signed_in("admin")
    visit(page, "Settings")
    open_tab(page, "Users")
    page.get_by_role("textbox", name="Username").fill("night.shift")
    page.get_by_role("textbox", name="Name", exact=True).last.fill("Night Shift")
    page.get_by_role("textbox", name="Temporary password").fill(PASSWORD)
    press(page, "Add user")
    page.get_by_text("night.shift added").wait_for()
    open_tab(page, "Database")
    press(page, "Back up now")
    assert len(list((home / "backups").iterdir())) == 1
    open_tab(page, "Audit trail")
    assert page.get_by_role("region", name="Audit trail").is_visible()


def test_wrong_credentials_and_signing_out(browser: Browser, live: str) -> None:
    context = browser.new_context()
    page = context.new_page()
    page.goto(f"{live}/settings")  # straight to a page without a session
    assert page.url.endswith("/auth/sign-in")
    page.fill("#username", "admin")
    page.fill("#password", "not the password")
    page.click("button[type=submit]")
    assert page.get_by_role("alert").is_visible()
    sign_in(page, live, "admin")
    page.get_by_role("button", name="admin").click()
    page.get_by_role("link", name="Sign out").click()
    page.wait_for_url("**/auth/sign-in*")
    assert len(context.pages) == 1  # no second tab that still shows the dashboard
    page.goto(live)
    assert "/auth/sign-in" in page.url
    context.close()


def test_data_settings_and_sessions_survive_a_restart(browser: Browser, tmp_path: Path) -> None:
    prepare_home(tmp_path, scenario="chattering")
    context = browser.new_context()
    page = context.new_page()
    with serve(tmp_path) as url:
        sign_in(page, url, "admin")
        total = page.locator(".op-kpi .value").first.inner_text()
        cookies = context.cookies()
    with serve(tmp_path) as url:  # a new process on the same folder
        context.clear_cookies()
        context.add_cookies(cookies)
        page.goto(url)
        settle(page)
        assert page.locator(".op-kpi .value").first.inner_text() == total != "0"
    context.close()
