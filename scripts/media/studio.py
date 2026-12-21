"""Record the running dashboard and turn recordings into 1080p video.

Frames come from Microsoft Edge itself (the screencast of its developer protocol), each with the
time it was drawn, so the video shows the application at its real speed. The only addition is a
drawn mouse pointer, because the browser does not include the pointer in its own frames. The
picture is 1920 x 1000; the strip of 80 pixels below it holds captions and never covers the page.
"""

from __future__ import annotations

import base64
import json
import subprocess
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import imageio_ffmpeg
from playwright.sync_api import CDPSession, Locator, Page, sync_playwright

WIDTH, HEIGHT, STRIP = 1920, 1080, 80
FPS = 30
SCALE = 1.25
ENCODE = ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]

_POINTER = """
addEventListener('DOMContentLoaded', () => {
  const p = document.createElement('div');
  p.innerHTML = `<svg width="22" height="30" viewBox="0 0 22 30"><path d="M2 2v22l5.6-5.2 3.9 8.6
    3.8-1.7-3.8-8.4H19z" fill="#fff" stroke="#101820" stroke-width="1.6"/></svg>`;
  p.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none;'
    + 'transform:translate(-60px,-60px)';
  document.documentElement.append(p);
  addEventListener('mousemove', e => {
    p.style.transform = `translate(${e.clientX - 2}px,${e.clientY - 2}px)`;
  }, true);
  addEventListener('mousedown', e => {
    const r = document.createElement('div');
    r.style.cssText = `position:fixed;left:${e.clientX - 16}px;top:${e.clientY - 16}px;width:32px;`
      + 'height:32px;border-radius:50%;border:2px solid #3cc4bd;z-index:2147483646;'
      + 'pointer-events:none';
    document.documentElement.append(r);
    r.animate([{transform: 'scale(.3)', opacity: 1}, {transform: 'scale(1.3)', opacity: 0}], 450)
      .onfinish = () => r.remove();
  }, true);
});
"""


def ffmpeg(*arguments: object, cwd: Path | None = None) -> str:
    """Run ffmpeg and return what it reported. Raise when it fails."""
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-y", *map(str, arguments)]
    answer = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=cwd,
        check=False,
    )  # fmt: skip
    if answer.returncode:
        raise RuntimeError(f"ffmpeg failed:\n{answer.stderr[-2500:]}")
    return answer.stderr


def box_of(target: Locator) -> tuple[float, float, float, float]:
    """Left, top, width and height of a visible element."""
    box = target.bounding_box()
    if box is None:
        raise RuntimeError(f"{target} is not visible")
    return box["x"], box["y"], box["width"], box["height"]


class Recorder:
    """Records one browser page and works it at a pace people can follow."""

    def __init__(self, page: Page, folder: Path) -> None:
        self.page, self.folder = page, folder
        folder.mkdir(parents=True, exist_ok=True)
        self.frames: list[tuple[float, str]] = []
        self.marks: list[dict[str, Any]] = []
        self._session: CDPSession = page.context.new_cdp_session(page)
        self._session.on("Page.screencastFrame", self._store)

    def _store(self, event: dict[str, Any]) -> None:
        name = f"{len(self.frames):06}.jpg"
        (self.folder / name).write_bytes(base64.b64decode(event["data"]))
        self.frames.append((event["metadata"]["timestamp"], name))
        self._session.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

    def start(self) -> None:
        self._session.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 92, "maxWidth": WIDTH, "maxHeight": HEIGHT - STRIP},
        )
        self.pause(0.3)

    def stop(self) -> None:
        self.pause(0.4)
        self._session.send("Page.stopScreencast")
        self.marks.append({"at": time.time(), "key": "end", "caption": ""})

    def scene(self, key: str, caption: str) -> None:
        """Name what follows. Captions change with the scene."""
        self.marks.append({"at": time.time(), "key": key, "caption": caption})

    # --- working the page -----------------------------------------------------------------

    def pause(self, seconds: float) -> None:
        self.page.wait_for_timeout(seconds * 1000)

    def glide(self, x: float, y: float) -> None:
        self.page.mouse.move(x, y, steps=22)

    def click(self, target: Locator, *, hold: float = 0.35) -> None:
        target.scroll_into_view_if_needed()
        x, y, width, height = box_of(target)
        self.glide(x + width / 2, y + height / 2)
        self.pause(hold)
        self.page.mouse.down()
        self.page.mouse.up()

    def type(self, target: Locator, text: str) -> None:
        self.click(target)
        self.page.keyboard.press("Control+A")
        self.page.keyboard.type(text, delay=55)

    def scroll(self, pixels: int) -> None:
        """Scroll evenly, so that the viewer can follow."""
        steps = max(1, abs(pixels) // 40)
        self.page.mouse.move(1526, 500)  # the margin, so that no table scrolls instead
        for _ in range(steps):
            self.page.mouse.wheel(0, pixels / steps)
            self.page.wait_for_timeout(28)
        self.pause(0.4)

    # --- result ---------------------------------------------------------------------------

    def save(self, target: Path) -> list[dict[str, Any]]:
        """Encode the frames at their real timing. Returns the scenes with start times."""
        begin, finish = self.frames[0][0], self.marks[-1]["at"]
        listing = []
        for index, (moment, name) in enumerate(self.frames):
            following = self.frames[index + 1][0] if index + 1 < len(self.frames) else finish
            listing.append(f"file '{name}'\nduration {max(following - moment, 0.001):.6f}")
        listing.append(f"file '{self.frames[-1][1]}'")
        (self.folder / "frames.txt").write_text("\n".join(listing), encoding="utf-8")
        ffmpeg(
            "-f", "concat", "-safe", 0, "-i", "frames.txt", "-vf",
            f"fps={FPS},scale={WIDTH}:{HEIGHT - STRIP}:flags=lanczos", "-crf", 14, *ENCODE,
            target.resolve(), cwd=self.folder,
        )  # fmt: skip
        scenes = [{**item, "at": max(0.0, round(item["at"] - begin, 3))} for item in self.marks]
        target.with_suffix(".json").write_text(json.dumps(scenes, indent=1), encoding="utf-8")
        return scenes


@contextmanager
def recording_browser() -> Iterator[Page]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel="msedge", args=[f"--force-device-scale-factor={SCALE}", "--hide-scrollbars"]
        )
        context = browser.new_context(
            viewport={"width": int(WIDTH / SCALE), "height": int((HEIGHT - STRIP) / SCALE)},
            accept_downloads=True,
        )
        context.add_init_script(_POINTER)
        page = context.new_page()
        page.set_default_timeout(30_000)
        try:
            yield page
        finally:
            browser.close()


# --- captions -----------------------------------------------------------------------------


def _clock(seconds: float, separator: str = ".") -> str:
    whole = int(seconds)
    if separator == ",":
        return (
            f"{whole // 3600:02}:{whole // 60 % 60:02}:{whole % 60:02},{seconds % 1 * 1000:03.0f}"
        )
    return f"{whole // 3600}:{whole // 60 % 60:02}:{whole % 60:02}.{int(seconds % 1 * 100):02}"


Cue = tuple[float, float, str]
"""Start, end and text of one caption."""


def write_ass(path: Path, cues: Sequence[Cue], badge: str, length: float) -> None:
    """Captions in the strip, with a permanent badge at its right end."""
    style = "0,0,1,0,0"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {WIDTH}", f"PlayResY: {HEIGHT}",
        "WrapStyle: 0", "", "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,BackColour,Bold,BorderStyle,Outline,Shadow,"
        "Alignment,MarginL,MarginR,MarginV,Encoding",
        f"Style: Caption,Segoe UI,30,&H00F3EDE6,&H00000000,{style[0]},1,0,0,1,40,420,14,1",
        "Style: Badge,Segoe UI Semibold,24,&H003BA2E9,&H00000000,0,1,0,0,3,40,40,24,1",
        "", "[Events]", "Format: Layer,Start,End,Style,Text",
        f"Dialogue: 0,{_clock(0)},{_clock(length)},Badge,{badge}",
    ]  # fmt: skip
    for start, end, text in cues:
        lines.append(f"Dialogue: 0,{_clock(start)},{_clock(end)},Caption,{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def write_srt(path: Path, cues: Sequence[Cue]) -> None:
    blocks = [
        f"{number}\n{_clock(start, ',')} --> {_clock(end, ',')}\n{text}\n"
        for number, (start, end, text) in enumerate(cues, 1)
    ]
    path.write_text("\n".join(blocks), encoding="utf-8")


def duration(path: Path) -> float:
    """Length in seconds, measured by decoding the whole file."""
    report = ffmpeg("-i", path, "-f", "null", "-")
    last = [part for part in report.split("time=")[1:] if part[0].isdigit()][-1]
    hours, minutes, seconds = last.split()[0].split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
