"""Build the three-minute explanation video and its narration script.

    .venv\\Scripts\\python.exe scripts\\media\\build_explanation.py

Run record_demo.py and scripts/capture_screenshots.py first: the footage and the screenshots come
from them. The voice is one that Windows already includes, so no text leaves this computer. Speech,
captions, pictures and docs/VIDEO_NARRATION_SCRIPT.md are all made from SECTIONS below.
"""

from __future__ import annotations

import csv
import itertools
import json
import subprocess
import sys
import wave
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent)]

from studio import (  # noqa: E402
    ENCODE,
    FPS,
    HEIGHT,
    STRIP,
    WIDTH,
    duration,
    ffmpeg,
    write_ass,
    write_srt,
)

BUILD = ROOT / "media-build"
WORK = BUILD / "explanation"
VIDEO = ROOT / "deliverables" / "videos" / "OTPulse_Project_Explanation.mp4"
SCRIPT = ROOT / "docs" / "VIDEO_NARRATION_SCRIPT.md"
SCREENSHOTS = ROOT / "deliverables" / "screenshots"
VOICE, RATE = "Mark", 0.96
LEAD, GAP = 0.5, 0.35
"""Silence before the first and between two sentences of a section, in seconds."""
INNER = HEIGHT - STRIP

SPOKEN = {
    "OTPulse": "O T Pulse",
    "SCADA": "skayda",
    "OPC UA": "O P C U A",
    "JSON": "jason",
    "SQLite": "S Q Light",
}
"""How the voice has to read names that it would otherwise mispronounce."""


@dataclass(frozen=True)
class Line:
    """One spoken sentence and what is on screen while it is heard."""

    text: str
    shot: str
    """``card:name:step``, ``clip:scene:offset`` or ``still:file``."""


@dataclass(frozen=True)
class Section:
    start: int
    title: str
    lines: tuple[Line, ...]


LENGTH = 180
SECTIONS = (
    Section(0, "Introduction", (
        Line("Operators in a control room can receive hundreds of alarms in a shift.",
             "card:title:0"),
        Line("When many arrive together, the important ones are easy to miss.", "clip:live:9"),
        Line("OTPulse reads SCADA alarm logs, finds problem patterns, and shows the evidence "
             "behind every result.", "card:title:1"),
        Line("All plant data in this video is simulated.", "card:title:2"),
    )),
    Section(20, "Architecture", (
        Line("The design has clear layers.", "card:architecture:0"),
        Line("Alarm logs arrive as CSV, Excel, or JSON files, or from the built-in plant "
             "simulator.", "card:architecture:1"),
        Line("An optional OPC UA adapter only reads values. It never writes.",
             "card:architecture:2"),
        Line("Records are checked, converted to UTC, and stored in a local SQLite database.",
             "card:architecture:3"),
        Line("Detection, correlation, and analytics work on that data, and a browser dashboard "
             "shows the results.", "card:architecture:4"),
    )),
    Section(45, "Alarm management", (
        Line("Each alarm is tracked as one event with its own history: active, acknowledged, and "
             "cleared.", "card:lifecycle:0"),
        Line("The Alarm Center lists every event with its priority, state, equipment, and "
             "duration.", "clip:alarms:0.8"),
        Line("Users search and filter the list, and open an event to see each recorded "
             "transition.", "clip:alarm_detail:0"),
        Line("During an import, accepted and rejected rows are shown before anything is stored.",
             "clip:preview:0"),
    )),
    Section(75, "Intelligence engine", (
        Line("The intelligence engine uses transparent rules, and engineers can change every "
             "threshold.", "still:settings.png"),
        Line("By default, an alarm flood starts when ten alarms activate within ten minutes, and "
             "ends when the count falls below five.", "clip:flood:1.6"),
        Line("A chattering alarm activates at least three times within sixty seconds, and clears "
             "each time in between.", "clip:chattering:2.2"),
        Line("The engine also finds standing alarms, repeated alarms, and bursts.",
             "card:detectors:0"),
        Line("Each detection states what was measured, which threshold was used, and which events "
             "support it.", "clip:evidence:0"),
    )),
    Section(110, "Event correlation", (
        Line("Event correlation links alarms that are close in time, for example on the same "
             "equipment or in the same area.", "clip:correlation:2.2"),
        Line("It also finds sequences that keep returning.", "clip:candidate:0"),
        Line("In this simulated pump failure, low suction pressure comes first, then high "
             "vibration, a pump trip, and low flow.", "card:chain:0"),
        Line("OTPulse marks the first alarm as a potential root cause candidate.",
             "clip:candidate:2.6"),
        Line("That is a place to start looking. It is not proof of cause.", "card:chain:1"),
    )),
    Section(140, "Dashboard and analytics", (
        Line("The dashboard calculates its figures from the recorded events.", "clip:overview:0.6"),
        Line("Trends show when the alarm load rises, and equipment analytics show which assets "
             "raise the most alarms.", "clip:comparison:0.6"),
        Line("Where data is missing, the page says so instead of estimating.", "clip:trends:1"),
        Line("The same calculations produce PDF, Excel, and CSV reports.",
             "still:generated-report-page-1.png"),
    )),
    Section(165, "Conclusion", (
        Line("OTPulse runs on a local computer and never sends commands to a plant.",
             "card:closing:0"),
        Line("It helps engineers review alarm performance with evidence they can check.",
             "card:closing:1"),
        Line("It is an analysis tool, not a safety system.", "card:closing:2"),
    )),
)  # fmt: skip


# --- narration ----------------------------------------------------------------------------


def speak() -> list[list[float]]:
    """Speak every sentence. Returns the start time of each, per section."""
    starts: list[list[float]] = []
    track = np.zeros(0)
    for section, following in itertools.zip_longest(SECTIONS, SECTIONS[1:]):
        limit = following.start if following else LENGTH
        moment, times = section.start + LEAD, []
        for number, line in enumerate(section.lines):
            stem = WORK / f"voice-{section.start:03}-{number}"
            spoken = escape(line.text)
            for name, sound in SPOKEN.items():
                spoken = spoken.replace(name, f'<sub alias="{sound}">{name}</sub>')
            stem.with_suffix(".txt").write_text(spoken, encoding="utf-8")
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                 str(Path(__file__).with_name("speak.ps1")), str(stem.with_suffix(".txt")),
                 str(stem.with_suffix(".wav")), VOICE, str(RATE)],
                check=True, capture_output=True,
            )  # fmt: skip
            with wave.open(str(stem.with_suffix(".wav"))) as sound_file:
                rate = sound_file.getframerate()
                sound = np.frombuffer(sound_file.readframes(sound_file.getnframes()), np.int16)
            audible = np.flatnonzero(np.abs(sound) > 200)
            sound = sound[audible[0] : audible[-1] + rate // 20] / 32768
            if not track.size:
                track = np.zeros(LENGTH * rate)
            first = round(moment * rate)
            track[first : first + sound.size] += sound
            times.append(moment)
            moment += sound.size / rate + GAP
        print(f"{section.title}: {moment - GAP - section.start:.1f} of {limit - section.start} s")
        if moment - GAP > limit - 0.2:
            raise RuntimeError(f"The narration of {section.title!r} does not fit")
        starts.append(times)
    with wave.open(str(WORK / "narration.wav"), "wb") as result:
        result.setnchannels(1)
        result.setsampwidth(2)
        result.setframerate(rate)
        result.writeframes((np.clip(track, -1, 1) * 32767).astype(np.int16).tobytes())
    return starts


# --- diagrams -----------------------------------------------------------------------------

_STYLE = """
* { box-sizing: border-box; margin: 0; }
body { width: 1920px; height: 1000px; background: #0a131c; color: #e6edf3; overflow: hidden;
  font: 28px/1.4 "Segoe UI Variable Text", "Segoe UI", sans-serif; display: grid;
  place-content: center; }
h1, h2, h3 { font-family: Bahnschrift, "Segoe UI", sans-serif; font-weight: 600; }
h2 { font-size: 46px; margin-bottom: 54px; }
.muted { color: #a9b8c6; } .amber { color: #e9a23b; }
.box { background: #0f1c28; border: 2px solid #22384a; border-radius: 8px; padding: 24px 28px; }
.box h3 { font-size: 30px; margin-bottom: 8px; } .box p { color: #a9b8c6; font-size: 23px; }
.on { border-color: #1fa5a0; background: #12292f; }
.off { opacity: .38; }
.row { display: flex; align-items: center; gap: 22px; }
.arrow { color: #5f7486; font-size: 46px; }
"""


def card_title(step: int) -> str:
    logo = (ROOT / "src/otpulse/ui/assets/logo.svg").read_text(encoding="utf-8")
    logo = logo.replace("<svg ", '<svg style="width:620px;height:auto" ', 1)
    points = "".join(
        f'<div class="box on" style="width:430px"><h3>{name}</h3><p>{note}</p></div>'
        for name, note in (
            ("Read", "SCADA alarm logs"),
            ("Detect", "Floods, chattering and more"),
            ("Show evidence", "Every result links to events"),
        )
    )
    notice = '<p class="amber" style="font-size:32px">All plant data in this video is simulated</p>'
    return f"""<div style="text-align:center">{logo}
      <p class="muted" style="font-size:36px;margin:26px 0 60px">
        Industrial SCADA alarm intelligence and analytics</p>
      <div class="row" style="justify-content:center;visibility:{"visible" if step else "hidden"}">
        {points}</div>
      <div style="margin-top:56px;visibility:{"visible" if step > 1 else "hidden"}">{notice}</div>
    </div>"""


def card_architecture(step: int) -> str:
    def box(number: int, title: str, note: str) -> str:
        state = "" if not step else "on" if number == step else "" if number < step else "off"
        return f'<div class="box {state}"><h3>{title}</h3><p>{note}</p></div>'

    arrow = '<div class="arrow">→</div>'
    column = 'style="display:grid;gap:22px;width:{}px"'
    sources = (
        box(1, "Alarm log files", "CSV, Excel, JSON")
        + box(1, "Plant simulator", "Eleven repeatable scenarios")
        + box(2, "OPC UA adapter", "Optional, reads only")
    )
    engine = (
        box(4, "Detection", "Six explainable rules")
        + box(4, "Correlation", "Time, assets, sequences")
        + box(4, "Analytics", "Key figures and trends")
    )
    return f"""<h2>Architecture</h2><div class="row">
      <div {column.format(380)}>{sources}</div>{arrow}
      <div {column.format(300)}>{box(3, "Check", "Validate rows, convert to UTC, find duplicates")}
      </div>{arrow}
      <div {column.format(270)}>{box(3, "SQLite", "One local database file")}</div>{arrow}
      <div {column.format(360)}>{engine}</div>{arrow}
      <div {column.format(290)}>{box(4, "Dashboard", "Nine pages in the browser")}
        {box(4, "Reports", "PDF, Excel, CSV")}</div></div>"""


def card_lifecycle(_: int) -> str:
    def state(color: str, title: str, note: str) -> str:
        return (
            f'<div class="box" style="width:390px;border-top:6px solid {color}">'
            f"<h3>{title}</h3><p>{note}</p></div>"
        )

    return f"""<h2>One alarm event, from activation to clear</h2>
      <div class="row">{state("#e5484d", "Active", "The limit is exceeded. Nobody has responded")}
        <div class="arrow">→</div>{state("#d98a1f", "Acknowledged", "An operator has seen it")}
        <div class="arrow">→</div>{state("#1fa5a0", "Cleared", "The process is back to normal")}
      </div><p class="muted" style="margin-top:44px;width:1320px">Alarms can also clear before
      anyone acknowledges them. If a log never recorded the clear, the event says so.</p>"""


def card_detectors(_: int) -> str:
    def tile(title: str, rule: str, marks: list[tuple[float, float]]) -> str:
        bars = "".join(
            f'<rect x="{x * 4.4:.1f}" y="8" width="{max(w * 4.4, 4):.1f}" height="26" rx="3" '
            'fill="#1fa5a0"/>'
            for x, w in marks
        )
        return (
            f'<div class="box" style="width:500px"><h3>{title}</h3>'
            f'<svg width="440" height="42" style="margin:6px 0 10px"><path d="M0 40H440" '
            f'stroke="#2a4456" stroke-width="2"/>{bars}</svg><p>{rule}</p></div>'
        )

    tiles = (
        tile("Alarm flood", "10 alarms within 10 minutes",
             [(30 + i * 3.1, 1.4) for i in range(14)])
        + tile("Chattering", "3 activations within 60 seconds",
               [(20 + i * 10, 4) for i in range(6)])
        + tile("Standing", "Active for 24 hours", [(8, 88)])
        + tile("Repeated", "5 returns within 60 minutes", [(6 + i * 19, 6) for i in range(5)])
        + tile("Burst", "6 activations of 4 different alarms within 60 seconds",
               [(44 + i * 2.4, 1.3) for i in range(6)])
        + tile("Threshold rule", "Limits that your engineers define", [(10, 14), (48, 30)])
    )  # fmt: skip
    return f"""<h2>Detection rules and their default thresholds</h2>
      <div style="display:grid;grid-template-columns:repeat(3,auto);gap:24px">{tiles}</div>"""


def card_chain(step: int) -> str:
    """The trip in the simulated pump failure log, with the times that the file contains."""
    path = ROOT / "sample_data" / "simulated_pump_failure.csv"
    wanted = {
        "P-101.SUCT LO": "Suction pressure low",
        "P-101.VIB HI": "Vibration high",
        "P-101.RUN TRIP": "Pump tripped",
        "FT-101.PV LO": "Flow low",
    }
    with path.open(encoding="utf-8", newline="") as file:
        rows = [
            (datetime.fromisoformat(row["Timestamp"]), f"{row['Tag']} {row['Condition']}")
            for row in csv.DictReader(file)
            if row["State"] == "ACTIVE"
        ]
    trip = next(moment for moment, name in rows if name == "P-101.RUN TRIP")
    near = {name: moment for moment, name in rows if abs((moment - trip).total_seconds()) < 120}
    first = near["P-101.SUCT LO"]
    boxes = []
    for number, (name, words) in enumerate(wanted.items()):
        after = (near[name] - first).total_seconds()
        when = "First" if not number else f"+{after:.0f} s"
        boxes.append(
            f'<div class="box {"on" if step and not number else ""}" style="width:370px">'
            f'<p style="font-size:30px;color:#3cc4bd">{when}</p><h3>{name}</h3><p>{words}</p></div>'
        )
    notice = (
        '<p class="amber" style="font-size:34px">A potential root cause candidate is a place to '
        "start looking. It is not proof of cause.</p>"
    )
    return f"""<h2>Simulated pump failure</h2>
      <div class="row">{'<div class="arrow">→</div>'.join(boxes)}</div>
      <div style="margin-top:56px;visibility:{"visible" if step else "hidden"}">{notice}</div>"""


def card_closing(step: int) -> str:
    logo = (ROOT / "src/otpulse/ui/assets/logo.svg").read_text(encoding="utf-8")
    logo = logo.replace("<svg ", '<svg style="width:520px;height:auto" ', 1)
    points = "".join(
        f'<p style="font-size:36px;margin-top:26px;opacity:{1 if step >= number else 0}">{text}</p>'
        for number, text in enumerate(
            (
                "Runs locally. Never sends commands to a plant",
                "Evidence that engineers can check",
                "An analysis tool, not a safety system",
            )
        )
    )
    return f'<div style="text-align:center">{logo}<div style="margin-top:40px">{points}</div></div>'


CARDS = {
    "title": card_title,
    "architecture": card_architecture,
    "lifecycle": card_lifecycle,
    "detectors": card_detectors,
    "chain": card_chain,
    "closing": card_closing,
}


def draw_cards() -> None:
    from playwright.sync_api import sync_playwright

    wanted = {line.shot for section in SECTIONS for line in section.lines if "card:" in line.shot}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": WIDTH, "height": INNER})
        for shot in sorted(wanted):
            _, name, step = shot.split(":")
            page.set_content(f"<style>{_STYLE}</style><main>{CARDS[name](int(step))}</main>")
            page.screenshot(path=WORK / f"card-{name}-{step}.png")
        browser.close()


# --- pictures -----------------------------------------------------------------------------


def film(starts: list[list[float]]) -> None:
    """One silent segment per sentence, cut at whole frames, joined to exactly LENGTH."""
    scenes = json.loads((BUILD / "dashboard.json").read_text(encoding="utf-8"))
    begin = {item["key"]: item["at"] for item in scenes}
    finish = {one["key"]: two["at"] for one, two in itertools.pairwise(scenes)}
    shots = [line.shot for section in SECTIONS for line in section.lines]
    cuts = [
        section.start if not number else moment - GAP / 2
        for section, times in zip(SECTIONS, starts, strict=True)
        for number, moment in enumerate(times)
    ]
    frames = [round(moment * FPS) for moment in [*cuts, LENGTH]]
    fit = (
        f"scale={WIDTH}:{INNER}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={WIDTH}:{INNER}:(ow-iw)/2:(oh-ih)/2:color=0x0a131c,setsar=1,fps={FPS}"
    )
    names = []
    for number, (shot, (first, last)) in enumerate(
        zip(shots, itertools.pairwise(frames), strict=True)
    ):
        kind, name, *rest = shot.split(":")
        if kind == "clip":
            offset = begin[name] + float(rest[0])
            available = finish[name] - offset
            source: list[object] = ["-ss", offset, "-t", available, "-i", BUILD / "dashboard.mp4"]
            if available < (last - first) / FPS:
                print(
                    f"{shot}: the last picture is held for {(last - first) / FPS - available:.1f} s"
                )
            picture = f"{fit},tpad=stop_mode=clone:stop_duration=30"
        else:
            image = WORK / f"card-{name}-{rest[0]}.png" if kind == "card" else SCREENSHOTS / name
            source = ["-loop", 1, "-i", image]
            picture = fit
        target = f"shot-{number:02}.mp4"
        ffmpeg(
            *source, "-vf", picture, "-frames:v", last - first, "-an", "-crf", 14, *ENCODE,
            WORK / target,
        )  # fmt: skip
        names.append(f"file '{target}'")
    (WORK / "shots.txt").write_text("\n".join(names), encoding="utf-8")


def finish_video(starts: list[list[float]]) -> None:
    lines = [line for section in SECTIONS for line in section.lines]
    moments = [moment for times in starts for moment in times]
    limits = [
        section.start + (following.start if following else LENGTH) - section.start
        for section, following in itertools.zip_longest(SECTIONS, SECTIONS[1:])
        for _ in section.lines
    ]
    cues = [
        (moment, min(after - 0.05, limit), line.text)
        for line, moment, after, limit in zip(
            lines, moments, [*moments[1:], LENGTH], limits, strict=True
        )
    ]
    write_ass(WORK / "captions.ass", cues, "SIMULATED PLANT DATA", LENGTH)
    VIDEO.parent.mkdir(parents=True, exist_ok=True)
    write_srt(VIDEO.with_suffix(".srt"), cues)
    ffmpeg(
        "-f", "concat", "-safe", 0, "-i", "shots.txt", "-i", "narration.wav", "-filter_complex",
        f"[0:v]pad={WIDTH}:{HEIGHT}:0:0:color=0x070e15,subtitles=captions.ass[v];"
        "[1:a]highpass=f=70,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]",
        "-map", "[v]", "-map", "[a]", "-crf", 19, *ENCODE, "-c:a", "aac", "-b:a", "160k",
        "-t", LENGTH, "-metadata", "title=OTPulse project explanation (simulated plant data)",
        VIDEO.resolve(), cwd=WORK,
    )  # fmt: skip


def describe(shot: str) -> str:
    kind, name, *_ = shot.split(":")
    words = name.replace("_", " ").replace("-", " ")
    return {
        "card": f"Diagram: {words}",
        "clip": f"Footage of the running application: {words}",
        "still": f"Screenshot: {name}",
    }[kind]


def write_script(starts: list[list[float]]) -> None:
    def clock(seconds: float) -> str:
        return f"{int(seconds) // 60}:{int(seconds) % 60:02}"

    words = sum(len(line.text.split()) for section in SECTIONS for line in section.lines)
    lines = [
        "# Narration script: OTPulse project explanation",
        "",
        f"Video: `deliverables/videos/{VIDEO.name}`, {clock(LENGTH)} minutes, {words} words. "
        "This file is written by `scripts/media/build_explanation.py` from the same text that is "
        "spoken and shown as captions.",
        "",
        f"The voice is Microsoft {VOICE}, which is part of Windows. It is a synthetic voice and "
        "sounds like one. To use a human voice, read the sentences below at the given times and "
        "replace the sound track.",
        "",
        "**Pronunciation:** "
        + "; ".join(f'{name} as "{sound}"' for name, sound in SPOKEN.items())
        + ".",
    ]
    for section, times, following in zip(
        SECTIONS, starts, [*(item.start for item in SECTIONS[1:]), LENGTH], strict=True
    ):
        lines += [
            "",
            f"## {clock(section.start)} to {clock(following)}: {section.title}",
            "",
            "| Time | Narration | On screen |",
            "|---|---|---|",
        ]
        lines += [
            f"| {clock(moment)} | {line.text} | {describe(line.shot)} |"
            for line, moment in zip(section.lines, times, strict=True)
        ]
    SCRIPT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    starts = speak()
    draw_cards()
    film(starts)
    finish_video(starts)
    write_script(starts)
    print(f"{VIDEO.relative_to(ROOT)}: {duration(VIDEO):.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
