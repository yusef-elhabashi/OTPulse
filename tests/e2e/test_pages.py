"""Every page in a real browser, compared with what SQL finds in the database file."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import zipfile
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from tests.e2e.live_app import (
    choose,
    open_tab,
    prepare_home,
    press,
    select_row,
    serve,
    set_period,
    settle,
    tick,
    visit,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.browser

ALARMS = "Alarm events, newest first"
EVENTS = """
    FROM alarm_events e JOIN alarm_definitions d ON d.id = e.definition_id
    JOIN equipment q ON q.id = d.equipment_id JOIN areas a ON a.id = q.area_id
"""


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("pages")
    prepare_home(folder)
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


def shown_count(page: Page) -> int:
    """The number in a heading such as "1,234 alarm events"."""
    text = page.get_by_role("heading", name=re.compile("alarm events$")).first.inner_text()
    return int(text.split()[0].replace(",", ""))


def card(page: Page, label: str) -> str:
    box = page.locator(".op-kpi", has=page.locator(".label", has_text=label))
    return box.locator(".value").inner_text()


def test_every_page_opens(signed_in, home: Path) -> None:
    page = signed_in()
    broken: list[str] = []
    page.on("pageerror", lambda error: broken.append(str(error)))
    for name in (
        "Overview", "Alarm Center", "Event Timeline", "Equipment", "Intelligence Center",
        "Analytics", "Reports", "Data Imports", "Settings",
    ):  # fmt: skip
        visit(page, name)
        assert page.locator('[data-testid="stAlertContentError"]').count() == 0, name
    assert broken == []
    assert "Page failed" not in (home / "logs" / "otpulse.log").read_text(encoding="utf-8")


def test_overview_figures_come_from_the_database(signed_in, sql) -> None:
    page = signed_in()
    assert card(page, "Total alarm events") == str(sql("SELECT count(*) FROM alarm_events"))
    assert card(page, "Active alarms") == str(
        sql("SELECT count(*) FROM alarm_events WHERE state LIKE 'ACTIVE%'")
    )
    assert card(page, "Critical alarms") == str(
        sql("SELECT count(*) FROM alarm_events WHERE priority = 'CRITICAL'")
    )
    for label, algorithm in (("Alarm floods", "ALARM_FLOOD"), ("Chattering", "CHATTERING")):
        found = sql("SELECT count(*) FROM detection_results WHERE algorithm = ?", algorithm)
        assert card(page, label) == str(found)
    for bucket in ("10 minutes", "Day", "Week", "Hour"):
        tick(page, bucket)
        assert page.locator(".js-plotly-plot").count() >= 2


def test_search_and_filters_in_the_alarm_center(signed_in, sql) -> None:
    page = signed_in()
    visit(page, "Alarm Center")
    search = page.get_by_role("textbox", name="Search", exact=True)
    search.fill("T-301")
    search.press("Enter")
    settle(page)
    assert shown_count(page) == sql(f"SELECT count(*) {EVENTS} WHERE q.tag = 'T-301'")
    choose(page, "Priority", "High")
    assert shown_count(page) == sql(
        f"SELECT count(*) {EVENTS} WHERE q.tag = 'T-301' AND e.priority = 'HIGH'"
    )
    search.fill("")
    search.press("Enter")
    settle(page)
    choose(page, "Area", "Intake")
    assert shown_count(page) == sql(
        f"SELECT count(*) {EVENTS} WHERE a.name = 'Intake' AND e.priority = 'HIGH'"
    )
    search.fill("no such alarm")
    search.press("Enter")
    settle(page)
    assert page.get_by_text("No alarms match").is_visible()


def test_an_alarm_opens_with_its_history(signed_in, sql) -> None:
    page = signed_in()
    visit(page, "Alarm Center")
    select_row(page, ALARMS, 1)
    assert page.get_by_role("heading", name="State transitions").is_visible()
    newest = sql("SELECT id FROM alarm_events ORDER BY activated_at DESC, id DESC LIMIT 1 OFFSET 1")
    steps = sql("SELECT count(*) FROM alarm_state_transitions WHERE event_id = ?", newest)
    assert page.locator(".op-steps li").count() == steps


def test_the_alarm_export_holds_the_filtered_alarms(signed_in, sql) -> None:
    page = signed_in()
    visit(page, "Alarm Center")
    choose(page, "Priority", "Critical")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download CSV").click()
    rows = list(csv.DictReader(io.StringIO(download.value.path().read_text("utf-8-sig"))))
    expected = sql("SELECT count(*) FROM alarm_events WHERE priority = 'CRITICAL'")
    assert len(rows) == shown_count(page) == expected
    assert {row["Priority"] for row in rows} == {"Critical"}


def test_the_period_applies_to_every_page(signed_in, sql) -> None:
    page = signed_in()
    set_period(page, "Last 24 hours")
    recent = sql(
        "SELECT count(*) FROM alarm_events WHERE activated_at >= "
        "(SELECT strftime('%Y-%m-%d %H:%M:%f', horizon, '-1 day') FROM data_sources)"
    )
    assert card(page, "Total alarm events") == str(recent)
    visit(page, "Alarm Center")
    assert shown_count(page) == recent
    set_period(page, "All data")
    assert shown_count(page) == sql("SELECT count(*) FROM alarm_events")


def test_the_timeline_window_and_selection(signed_in, sql) -> None:
    page = signed_in()
    visit(page, "Event Timeline")
    busiest = shown_count(page)
    tick(page, "Whole period")
    assert busiest < shown_count(page) == sql("SELECT count(*) FROM alarm_events")
    select_row(page, "Alarm events in order of activation", 2)
    assert page.get_by_text("No event selected").count() == 0
    press(page, "Open this event")
    assert page.locator(".op-title").inner_text() == "Alarm Center"
    assert page.get_by_role("heading", name="State transitions").is_visible()


def test_detections_and_correlations_are_explained(signed_in, sql) -> None:
    page = signed_in()
    visit(page, "Intelligence Center")
    for name, algorithm in (
        ("Alarm floods", "ALARM_FLOOD"), ("Chattering", "CHATTERING"),
        ("Standing alarms", "STANDING"), ("Repeated alarms", "REPEATED"), ("Bursts", "BURST"),
    ):  # fmt: skip
        found = sql("SELECT count(*) FROM detection_results WHERE algorithm = ?", algorithm)
        open_tab(page, f"{name} ({found})")
        panel = page.get_by_role("tabpanel")
        assert panel.get_by_role("heading", name="Thresholds used").is_visible()
        assert panel.get_by_role("heading", name="Evidence").is_visible()
        assert panel.locator(".op-finding p").inner_text()
    linked = sql("SELECT count(*) FROM event_correlations")
    open_tab(page, f"Event correlation ({linked})")
    panel = page.get_by_role("tabpanel")
    assert "Correlation is not proof of cause." in panel.inner_text()
    tick(page, re.compile("candidate", re.IGNORECASE))
    assert "It is not a confirmed cause." in panel.inner_text()
    select_row(page, "Events that support this result", 0)
    assert page.locator(".op-title").inner_text() == "Alarm Center"


def test_equipment_and_analytics_tabs(signed_in, sql) -> None:
    page = signed_in()
    visit(page, "Equipment")
    choose(page, "Equipment", "P-101")
    alarms = page.locator(".op-facts div", has=page.get_by_text("Alarms in period", exact=True))
    assert alarms.locator("dd").inner_text() == str(
        sql(f"SELECT count(*) {EVENTS} WHERE q.tag = 'P-101'")
    )
    open_tab(page, "Comparison")
    assert page.get_by_role("region", name="Equipment ranking").is_visible()
    open_tab(page, "Registry")
    assert page.get_by_role("region", name="Registered equipment").is_visible()
    visit(page, "Analytics")
    for name in ("Performance figures", "Period comparison", "Trends"):
        open_tab(page, name)
        assert page.get_by_role("tabpanel").inner_text()


@pytest.mark.parametrize(
    ("kind", "ending"), [("PDF", ".pdf"), ("Excel workbook", ".xlsx"), ("CSV files (ZIP)", ".zip")]
)
def test_reports_can_be_downloaded_and_agree_with_the_dashboard(
    signed_in, sql, kind: str, ending: str
) -> None:
    page = signed_in()
    total = card(page, "Total alarm events")
    visit(page, "Reports")
    tick(page, kind)
    press(page, "Create report")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download", exact=True).click()
    assert download.value.suggested_filename.endswith(ending)
    content = download.value.path().read_bytes()
    if ending == ".pdf":
        text = "\n".join(item.extract_text() for item in PdfReader(io.BytesIO(content)).pages)
        assert "SIMULATED DATA" in text
        assert re.search(rf"Total alarm events\s+{total}", text)
    elif ending == ".xlsx":
        book = load_workbook(io.BytesIO(content))
        figures = {row[0]: row[1] for row in book["KPIs"].iter_rows(values_only=True)}
        assert figures["Total alarm events"] == int(total)
        assert book["Alarms"].max_row - 1 == sql("SELECT count(*) FROM alarm_events")
    else:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            alarms = csv.reader(io.StringIO(archive.read("alarms.csv").decode("utf-8-sig")))
            assert len(list(alarms)) - 1 == int(total)
    set_period(page, "Last 24 hours")  # a finished report is not offered for other data
    assert page.get_by_role("button", name="Download", exact=True).count() == 0
