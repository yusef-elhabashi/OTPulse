"""Capture the screenshots from the running application.

    .venv\\Scripts\\python.exe scripts\\capture_screenshots.py [output folder]

Starts OTPulse on a temporary home with the simulated "Plant week" (seed 42) and photographs
every page in Microsoft Edge. The PDF report is created in the application, downloaded, and its
pages are rendered with the PDF engine that Windows includes.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.e2e.live_app import (  # noqa: E402
    edge,
    open_tab,
    prepare_home,
    press,
    select_row,
    serve,
    settle,
    sign_in,
    tick,
    visit,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page

SIZE = {"width": 1600, "height": 900}


def photograph(page: Page, path: Path) -> None:
    """The whole page where it is reasonably short, otherwise its upper part."""
    height = page.evaluate(
        "document.querySelector('[data-testid=stMainBlockContainer]').scrollHeight"
    )
    page.set_viewport_size({"width": SIZE["width"], "height": max(900, min(height, 1800))})
    settle(page)
    page.screenshot(path=path)
    page.set_viewport_size(SIZE)
    settle(page)
    print(path.name, flush=True)


def photograph_report(page: Page, target: Path, folder: Path) -> None:
    visit(page, "Reports")
    press(page, "Create report")
    photograph(page, target / "reports.png")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download", exact=True).click()
    report = folder / "report.pdf"
    download.value.save_as(report)
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(ROOT / "scripts" / "media" / "render_pdf.ps1"), str(report), str(folder)],
        check=True, capture_output=True,
    )  # fmt: skip
    for number, image in enumerate(sorted(folder.glob("page-*.png"))[:3], 1):
        name = f"generated-report-page-{number}.png"
        (target / name).write_bytes(image.read_bytes())
        print(name, flush=True)


def main() -> int:
    target = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "deliverables" / "screenshots"
    ).resolve()
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        home = Path(name)
        prepare_home(home)
        with serve(home) as url, edge() as browser:
            page = browser.new_page(viewport=SIZE, accept_downloads=True)
            page.goto(f"{url}/auth/sign-in")
            page.screenshot(path=target / "sign-in.png")
            sign_in(page, url, "engineer")
            photograph(page, target / "overview.png")
            visit(page, "Alarm Center")
            photograph(page, target / "alarm-center.png")
            select_row(page, "Alarm events, newest first", 5)
            photograph(page, target / "alarm-detail.png")
            visit(page, "Event Timeline")
            photograph(page, target / "event-timeline.png")
            visit(page, "Equipment")
            photograph(page, target / "equipment-analytics.png")
            open_tab(page, "Comparison")
            photograph(page, target / "equipment-comparison.png")
            visit(page, "Intelligence Center")
            photograph(page, target / "intelligence-center.png")
            open_tab(page, "Chattering")
            photograph(page, target / "chattering-evidence.png")
            open_tab(page, "Event correlation")
            tick(page, re.compile("candidate", re.IGNORECASE))
            photograph(page, target / "event-correlation.png")
            visit(page, "Analytics")
            photograph(page, target / "historical-trends.png")
            photograph_report(page, target, home)
            visit(page, "Data Imports")
            open_tab(page, "Import history")
            photograph(page, target / "data-imports.png")
            visit(page, "Settings")
            page.screenshot(path=target / "settings.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
