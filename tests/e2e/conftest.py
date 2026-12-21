"""Fixtures for tests that drive the running application in Microsoft Edge."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

import pytest

from tests.e2e.live_app import edge, sign_in

pytest.importorskip("playwright", reason="install requirements/dev.txt to run browser tests")

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

FAILED = "This page could not be shown"


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    from playwright.sync_api import Error

    driver = edge()
    try:
        running = driver.__enter__()
    except Error as error:
        pytest.skip(f"Microsoft Edge cannot be started: {str(error).splitlines()[0]}")
    yield running
    driver.__exit__(None, None, None)


@pytest.fixture
def signed_in(browser: Browser, live: str) -> Iterator[Callable[[str], Page]]:
    """Open a window for a user. Each gets its own cookies."""
    contexts = []

    def enter(username: str = "admin") -> Page:
        context = browser.new_context(
            viewport={"width": 1600, "height": 1000}, accept_downloads=True
        )
        contexts.append(context)
        page = context.new_page()
        page.set_default_timeout(10_000)
        sign_in(page, live, username)
        return page

    yield enter
    for context in contexts:
        for page in context.pages:
            assert page.get_by_text(FAILED).count() == 0, "a page failed, see logs/otpulse.log"
        context.close()
