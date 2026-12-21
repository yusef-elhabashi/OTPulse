"""Record the live demonstration: the real application, started and used from a clean folder.

    .venv\\Scripts\\python.exe scripts\\media\\record_demo.py

Needs Microsoft Edge and requirements/dev.txt. A console window opens for about half a minute,
because the first scene is the real start script. Intermediate files go to ``media-build``; the
video goes to ``deliverables/videos``. Nothing in it is mocked: every figure on screen is
calculated by the running application from simulated alarm data.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(Path(__file__).resolve().parent)]

from studio import (  # noqa: E402
    ENCODE,
    FPS,
    HEIGHT,
    STRIP,
    WIDTH,
    Recorder,
    box_of,
    duration,
    ffmpeg,
    recording_browser,
    write_ass,
    write_srt,
)
from tests.e2e.live_app import PASSWORD, prepare_home, settle  # noqa: E402

BUILD = ROOT / "media-build"
VIDEO = ROOT / "deliverables" / "videos" / "OTPulse_Live_Demonstration.mp4"
REPORTS = BUILD / "reports"
PORT = 8501
TITLE = "OTPulse demonstration"


# --- the real start script ----------------------------------------------------------------


def start_console(home: Path) -> subprocess.Popen[bytes]:
    """Open a console that runs start-otpulse.cmd. Its commands are echoed by cmd itself."""
    script = BUILD / "demo.cmd"
    script.write_text(
        f"@mode con: cols=100 lines=16\r\n@title {TITLE}\r\n@cd /d {ROOT}\r\n"
        "@%SystemRoot%\\System32\\timeout.exe /t 3 /nobreak >nul\r\n@prompt $P$G$S\r\n@echo on\r\n"
        f"call .\\start-otpulse.cmd --port {PORT} --no-browser\r\n",
        encoding="ascii",
    )
    return subprocess.Popen(
        ["conhost.exe", "cmd.exe", "/d", "/c", str(script)],
        env={**os.environ, "OTPULSE_HOME": str(home), "OTPULSE_UNATTENDED": "1"},
        creationflags=subprocess.CREATE_NEW_CONSOLE,
    )


def record_console(target: Path, seconds: float) -> None:
    """Record only that window, not the desktop."""
    deadline = time.monotonic() + 15
    while True:
        try:
            ffmpeg(
                "-f", "gdigrab", "-framerate", FPS, "-draw_mouse", 0, "-t", seconds,
                "-i", f"title={TITLE}", "-crf", 12, "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2",
                *ENCODE, target,
            )  # fmt: skip
            return
        except RuntimeError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)


def wait_for_server() -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://localhost:{PORT}/_stcore/health", timeout=2):
                return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("OTPulse did not start")


def stop_console(console: subprocess.Popen[bytes]) -> None:
    """End the processes this script started, and only those."""
    subprocess.run(
        ["taskkill", "/PID", str(console.pid), "/T", "/F"], capture_output=True, check=False
    )


# --- the dashboard ------------------------------------------------------------------------


class Demo:
    def __init__(self, rec: Recorder) -> None:
        self.rec, self.page = rec, rec.page

    def go(self, name: str) -> None:
        link = self.page.locator('[data-testid="stSidebar"]').get_by_role("link", name=name)
        self.rec.click(link)
        self.page.locator(".op-title", has_text=name).wait_for()
        settle(self.page)

    def press(self, name: str) -> None:
        self.rec.click(self.page.get_by_role("button", name=name).last)
        settle(self.page)

    def tab(self, name: str) -> None:
        self.rec.click(self.page.get_by_role("tab", name=name))
        settle(self.page)

    def choose(self, label: str, option: str) -> None:
        self.rec.click(self.page.get_by_role("combobox", name=label, exact=True).last)
        self.rec.pause(0.4)
        self.rec.click(self.page.get_by_role("option", name=option).first)
        self.page.keyboard.press("Escape")
        settle(self.page)

    def row(self, table: str, number: int) -> None:
        canvas = self.page.get_by_role("region", name=table).locator("canvas").first
        canvas.scroll_into_view_if_needed()
        x, y, _, _ = box_of(canvas)
        self.rec.glide(x + 18, y + 49 + 34 * number)
        self.rec.pause(0.4)
        self.page.mouse.down()
        self.page.mouse.up()
        settle(self.page)

    # --- scenes ---------------------------------------------------------------------------

    def sign_in(self) -> None:
        self.rec.scene(
            "sign_in", "Sign in. Every user has a role: viewer, engineer or administrator"
        )
        self.rec.type(self.page.locator("#username"), "engineer")
        self.rec.type(self.page.locator("#password"), PASSWORD)  # shown as dots by the page
        self.rec.click(self.page.locator("button[type=submit]"))
        settle(self.page)

    def overview(self) -> None:
        self.rec.scene("overview", "Overview: one simulated plant week, 522 alarm events")
        self.rec.glide(360, 130)
        self.rec.pause(2.5)
        self.rec.glide(560, 300)
        self.rec.pause(1.5)
        self.rec.scroll(620)
        self.rec.pause(2.5)
        self.rec.scroll(-700)

    def alarms(self) -> None:
        self.rec.scene("alarms", "Alarm Center: search and filter the alarm events")
        self.go("Alarm Center")
        self.rec.pause(1.2)
        search = self.page.get_by_role("textbox", name="Search", exact=True)
        self.rec.type(search, "P-101")
        search.press("Enter")
        settle(self.page)
        self.choose("Priority", "Critical")
        self.rec.pause(1.2)
        self.rec.scene("alarm_detail", "One alarm with every recorded state transition")
        self.row("Alarm events, newest first", 0)
        self.rec.scroll(600)
        self.rec.pause(3.2)
        self.rec.scroll(-700)

    def timeline(self) -> None:
        self.rec.scene("timeline", "Event Timeline: what happened, in order, on which equipment")
        self.go("Event Timeline")
        self.rec.pause(2.8)

    def import_file(self) -> None:
        self.rec.scene("import", "Data import: a simulated sample log, saved as a CSV file")
        self.go("Data Imports")
        self.rec.pause(1)
        sample = ROOT / "sample_data" / "simulated_pump_failure.csv"
        with self.page.expect_file_chooser() as chooser:
            self.rec.click(self.page.get_by_role("button", name="Upload", exact=True))
        chooser.value.set_files(sample)
        self.page.get_by_text("2. Map the columns").wait_for()
        settle(self.page)
        self.rec.pause(1)
        self.rec.scene(
            "mapping", "Columns are recognised. They can be changed before anything is stored"
        )
        self.rec.scroll(420)
        self.rec.pause(1.5)
        name = self.page.get_by_role("textbox", name="Name of the new data source")
        self.rec.type(name, "Simulated sample: Pump failure")
        name.press("Enter")
        settle(self.page)
        self.rec.scene(
            "preview", "The result is checked first: accepted, rejected and repeated rows"
        )
        self.rec.scroll(520)
        self.rec.pause(2.2)
        self.press("Store 93 records")
        self.page.get_by_text("93 records stored").wait_for()
        self.rec.pause(2.5)

    def simulate(self) -> None:
        self.rec.scene("simulate", "Simulator: start an alarm flood live, at 1800 times real speed")
        self.go("Settings")
        self.tab("Simulator")
        self.choose("Scenario", "Alarm flood")
        speed = self.page.get_by_role("spinbutton", name="Live speed")
        self.rec.type(speed, "1800")
        speed.press("Tab")
        settle(self.page)
        self.rec.click(self.page.get_by_role("button", name="Start live"))
        self.page.get_by_text("Simulation running").first.wait_for()
        self.rec.pause(1.5)
        self.rec.scene("live", "The Overview follows the running simulation without any click")
        self.go("Overview")
        self.page.get_by_text("Simulation running").first.wait_for(state="hidden", timeout=90_000)
        settle(self.page)
        self.rec.pause(2.2)

    def detections(self) -> None:
        self.rec.scene(
            "flood", "Detected: an alarm flood, with the measured values and the thresholds"
        )
        self.go("Intelligence Center")
        self.rec.pause(2.2)
        self.rec.scroll(330)
        self.rec.pause(3)
        self.rec.scene("evidence", "Every detection lists the alarm events that support it")
        self.rec.scroll(700)
        self.rec.pause(2.5)
        self.rec.scroll(-1200)
        self.rec.scene("chattering_run", "A second scenario: a chattering tank level alarm")
        self.go("Settings")
        self.tab("Simulator")
        self.choose("Scenario", "Chattering alarm")
        self.press("Run at once")
        self.rec.pause(0.8)
        self.rec.scene(
            "chattering", "Detected: one alarm that switches on and off every few seconds"
        )
        self.go("Intelligence Center")
        self.tab("Chattering (2)")
        self.rec.scroll(300)
        self.rec.pause(3)
        self.rec.scroll(-500)

    def correlation(self) -> None:
        self.rec.scene("correlation", "Event correlation in the imported pump failure log")
        self.choose("Data source", "Simulated sample: Pump failure")
        self.tab("Event correlation")
        self.rec.pause(1.6)
        self.rec.scene("candidate", "A potential root cause candidate. It is not a confirmed cause")
        option = self.page.get_by_role("radio", name="candidate").first
        self.rec.click(option)
        settle(self.page)
        self.rec.scroll(460)
        self.rec.pause(3.6)
        self.rec.scroll(-700)

    def analytics(self) -> None:
        self.rec.scene("equipment", "Equipment analytics: one asset in depth")
        self.choose("Data source", "Simulation 1: Plant week")
        self.go("Equipment")
        self.rec.pause(2.2)
        self.rec.scene("comparison", "Equipment compared by alarm count, priority and detections")
        self.tab("Comparison")
        self.rec.pause(2.6)
        self.rec.scene("trends", "Analytics: trends, time of day and alarm duration")
        self.go("Analytics")
        self.rec.pause(2)
        self.rec.scroll(560)
        self.rec.pause(2.2)
        self.rec.scroll(-700)
        self.rec.scene("figures", "Performance figures come from recorded data only")
        self.tab("Performance figures")
        self.rec.pause(2.6)

    def report(self) -> None:
        self.rec.scene("report", "Reports use the same calculations as the dashboard")
        self.go("Reports")
        self.press("Create report")
        button = self.page.get_by_role("button", name="Download", exact=True)
        with self.page.expect_download() as download:
            self.rec.click(button)
        REPORTS.mkdir(parents=True, exist_ok=True)
        download.value.save_as(REPORTS / "report.pdf")
        self.rec.pause(1.5)


def record_dashboard() -> None:
    with recording_browser() as page:
        page.goto(f"http://localhost:{PORT}/")
        rec = Recorder(page, BUILD / "frames")
        demo = Demo(rec)
        rec.start()
        demo.sign_in()
        demo.overview()
        demo.alarms()
        demo.timeline()
        demo.import_file()
        demo.simulate()
        demo.detections()
        demo.correlation()
        demo.analytics()
        demo.report()
        rec.stop()
        rec.save(BUILD / "dashboard.mp4")


# --- putting it together ------------------------------------------------------------------


def render_report_pages() -> list[Path]:
    pages = BUILD / "report-pages"
    shutil.rmtree(pages, ignore_errors=True)
    pages.mkdir(parents=True)
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         str(Path(__file__).with_name("render_pdf.ps1")), str(REPORTS / "report.pdf"), str(pages)],
        check=True, capture_output=True,
    )  # fmt: skip
    return sorted(pages.glob("page-*.png"))


def assemble() -> None:
    """Console, dashboard and report pages in one video, with captions below the picture."""
    inner = HEIGHT - STRIP
    console, dashboard = BUILD / "console.mp4", BUILD / "dashboard.mp4"
    pages = render_report_pages()[:4]
    seconds_per_page = 2.5
    lengths = [duration(console), duration(dashboard), seconds_per_page * len(pages)]
    scenes = json.loads(dashboard.with_suffix(".json").read_text(encoding="utf-8"))
    cues = [(0.0, lengths[0], "Starting OTPulse with start-otpulse.cmd (console window)")]
    for scene, following in itertools.pairwise(scenes):
        cues.append((lengths[0] + scene["at"], lengths[0] + following["at"], scene["caption"]))
    cues.append(
        (lengths[0] + lengths[1], sum(lengths), "Pages of the PDF report that was just downloaded")
    )
    VIDEO.parent.mkdir(parents=True, exist_ok=True)
    write_ass(BUILD / "demo.ass", cues, "SIMULATED PLANT DATA", sum(lengths))
    write_srt(VIDEO.with_suffix(".srt"), cues)
    fit = (
        f"scale={WIDTH}:{inner}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={WIDTH}:{inner}:(ow-iw)/2:(oh-ih)/2:color=0x0a131c,setsar=1,fps={FPS}"
    )
    inputs: list[object] = ["-i", console, "-i", dashboard]
    for page in pages:
        inputs += ["-loop", 1, "-t", seconds_per_page, "-i", page]
    count = 2 + len(pages)
    graph = ";".join(f"[{index}:v]{fit}[v{index}]" for index in range(count))
    graph += (
        ";" + "".join(f"[v{index}]" for index in range(count)) + f"concat=n={count}:v=1:a=0,"
        f"pad={WIDTH}:{HEIGHT}:0:0:color=0x070e15,subtitles=demo.ass[out]"
    )
    ffmpeg(
        *inputs, "-filter_complex", graph, "-map", "[out]", "-crf", 19, *ENCODE,
        "-metadata", "title=OTPulse live demonstration (simulated plant data)",
        VIDEO.resolve(), cwd=BUILD,
    )  # fmt: skip


def main() -> int:
    if "--assemble" not in sys.argv:
        home = BUILD / "home"
        for folder in (home, BUILD / "frames", REPORTS):
            shutil.rmtree(folder, ignore_errors=True)
        home.mkdir(parents=True)
        prepare_home(home)
        console = start_console(home)
        try:
            record_console(BUILD / "console.mp4", 11)
            wait_for_server()
            record_dashboard()
        finally:
            stop_console(console)
    assemble()
    print(f"{VIDEO.relative_to(ROOT)}: {duration(VIDEO):.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
