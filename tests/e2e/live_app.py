"""A real OTPulse server on a temporary home, driven in Microsoft Edge.

Used by the browser tests, the documentation screenshots and the demo video, so all three
show the same running application. The accounts exist only in the temporary home.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from otpulse.application import Application
from otpulse.config import AppConfig
from otpulse.domain.enums import Role
from otpulse.security.permissions import LOCAL_OPERATOR

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

PASSWORD = "harbour lantern 47 oak"
"""Exists only in temporary test databases."""

ENGINEER = "engineer"
PLANT_START = datetime(2026, 1, 5, tzinfo=UTC)


def prepare_home(home: Path, *, scenario: str | None = "plant_week", seed: int = 42) -> None:
    """Create the database, one account per role and optionally a simulated data source."""
    application = Application(AppConfig(home=home))
    application.auth.create_first_administrator("admin", "Plant Administrator", PASSWORD)
    with application.database.session() as session:
        for name, title, role in (
            (ENGINEER, "Automation Engineer", Role.ENGINEER),
            ("viewer", "Shift Supervisor", Role.VIEWER),
        ):
            user = application.auth.add_user(session, name, title, role, PASSWORD)
            user.must_change_password = False
    if scenario:
        application.simulate_instantly(LOCAL_OPERATOR, scenario, seed, PLANT_START)
    application.close()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@contextmanager
def serve(home: Path) -> Iterator[str]:
    """Run the server as its own process and yield its address."""
    port = _free_port()
    log = home / "server.log"
    with log.open("wb") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "otpulse", "run", "--port", str(port), "--no-browser"],
            env={**os.environ, "OTPULSE_HOME": str(home)},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        url = f"http://localhost:{port}"
        try:
            _wait_until_up(url, process, log)
            yield url
        finally:
            process.terminate()
            process.wait(timeout=30)


def _wait_until_up(url: str, process: subprocess.Popen[bytes], log: Path) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=2):
                return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"The server did not start:\n{log.read_text(errors='replace')[-3000:]}")


@contextmanager
def edge() -> Iterator[Browser]:
    """The Microsoft Edge that Windows 11 already includes; nothing is downloaded."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        try:
            yield browser
        finally:
            browser.close()


def settle(page: Page, timeout: int = 45_000) -> None:
    """Wait until Streamlit has finished running and every placeholder is replaced."""
    page.wait_for_selector('[data-testid="stApp"]', timeout=timeout)
    page.evaluate("window.__calm = 0")  # a click needs a moment before its run starts
    page.wait_for_function(
        """() => {
            const app = document.querySelector('[data-testid="stApp"]');
            const idle = app && app.getAttribute('data-test-script-state') !== 'running';
            const loading = document.querySelector('[data-testid="stSkeleton"]');
            const title = document.querySelector('.op-title');
            if (!(idle && title && !loading)) { window.__calm = 0; return false; }
            window.__calm = window.__calm || performance.now();
            return performance.now() - window.__calm > 700;
        }""",
        timeout=timeout,
    )


def sign_in(page: Page, url: str, username: str) -> None:
    page.goto(f"{url}/auth/sign-in")
    page.fill("#username", username)
    page.fill("#password", PASSWORD)
    page.click("button[type=submit]")
    settle(page)


# --- working the pages like a person would ------------------------------------------------


def visit(page: Page, name: str) -> None:
    """Follow the sidebar link, which keeps the session's data source and period."""
    page.locator('[data-testid="stSidebar"]').get_by_role("link", name=name).click()
    page.locator(".op-title", has_text=name).wait_for()
    settle(page)


def choose(page: Page, label: str, option: str) -> None:
    """Pick an option of a select box or add one to a multiselect."""
    page.get_by_role("combobox", name=label, exact=True).last.click()
    page.get_by_role("option", name=option).first.click()
    page.keyboard.press("Escape")
    settle(page)


def open_tab(page: Page, name: str) -> None:
    page.get_by_role("tab", name=name).click()
    settle(page)


def press(page: Page, name: str) -> None:
    page.get_by_role("button", name=name).last.click()
    settle(page)


def select_row(page: Page, table: str, row: int) -> None:
    """Tick a row of a data table. The table is a canvas, so the click goes to a position."""
    canvas = page.get_by_role("region", name=table).locator("canvas").first
    canvas.scroll_into_view_if_needed()
    box = canvas.bounding_box()
    assert box is not None
    page.mouse.click(box["x"] + 18, box["y"] + 49 + 34 * row)
    settle(page)


def tick(page: Page, name: str | re.Pattern[str]) -> None:
    """Choose a radio button, or a button of a segmented control."""
    option = page.get_by_role("radio", name=name, exact=isinstance(name, str)).first
    option.locator("xpath=(ancestor::label | self::button)[1]").click()
    settle(page)


def set_period(page: Page, preset: str) -> None:
    page.get_by_role("button", name=re.compile("^(Last|All|Custom)")).first.click()
    tick(page, preset)
    page.keyboard.press("Escape")
    settle(page)
