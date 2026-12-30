"""Reproducible simulation scenarios.

Each scenario states which detections it is built to trigger. The test suite runs every
scenario and checks that claim, so the list also documents how each algorithm can be tried.
Scripted alarms are placed first; everyday alarms fill the time around them.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from otpulse.domain.enums import DetectionAlgorithm as Found
from otpulse.domain.inhibits import Inhibits
from otpulse.domain.records import CanonicalRecord
from otpulse.errors import InputError
from otpulse.simulator.plant import POINTS
from otpulse.simulator.timeline import HOUR, MINUTE, Timeline


@dataclass(frozen=True, slots=True)
class Scenario:
    key: str
    name: str
    description: str
    hours: float
    build: Callable[[Timeline], None]
    triggers: frozenset[Found] = frozenset()
    """Detections this scenario is designed to produce with default thresholds."""

    def generate(self, seed: int, start: datetime) -> list[CanonicalRecord]:
        """The same seed and start always give the same records."""
        rng = random.Random(f"{self.key}:{seed}")  # noqa: S311 - not used for security
        timeline = Timeline(rng, self.hours)
        self.build(timeline)
        return timeline.records(start)


# --- building blocks ----------------------------------------------------------------------


def _pump_degrades(plant: Timeline, at: float, pump: str = "P-101") -> None:
    """Suction drops, vibration follows. The warning signs before a failure."""
    plant.alarm(f"{pump}.SUCT.LO", at, plant.jitter(4 * MINUTE))
    plant.alarm(f"{pump}.VIB.HI", at + plant.jitter(14), plant.jitter(5 * MINUTE))


def _pump_fails(plant: Timeline, at: float) -> None:
    """Vibration climbs within seconds, the interlock trips the pump, and flow is lost."""
    plant.alarm("P-101.SUCT.LO", at, plant.jitter(8 * MINUTE))
    plant.alarm("P-101.VIB.HI", at + plant.jitter(12), plant.jitter(5 * MINUTE))
    plant.alarm("P-101.VIB.HIHI", at + plant.jitter(25, 0.1), plant.jitter(3 * MINUTE))
    plant.alarm("M-101.CURR.HI", at + plant.jitter(33, 0.05), plant.jitter(2 * MINUTE))
    plant.alarm("P-101.RUN.TRIP", at + plant.jitter(41, 0.05), plant.jitter(40 * MINUTE))
    plant.alarm("FT-101.PV.LO", at + plant.jitter(50, 0.05), plant.jitter(35 * MINUTE))
    plant.alarm("FT-101.PV.LOLO", at + plant.jitter(64, 0.05), plant.jitter(30 * MINUTE))


def _motor_overloads(plant: Timeline, at: float) -> None:
    plant.alarm("M-401.CURR.HI", at, plant.jitter(12 * MINUTE))
    plant.alarm("M-401.WIND.HI", at + plant.jitter(80), plant.jitter(25 * MINUTE))
    plant.alarm("M-401.WIND.HIHI", at + plant.jitter(170, 0.08), plant.jitter(20 * MINUTE))
    plant.alarm("M-401.OVLD.TRIP", at + plant.jitter(215, 0.05), plant.jitter(45 * MINUTE))
    plant.alarm("P-401.RUN.TRIP", at + plant.jitter(232, 0.02), plant.jitter(45 * MINUTE))
    plant.alarm("PT-401.PV.LO", at + plant.jitter(255, 0.02), plant.jitter(30 * MINUTE))


def _overheats(plant: Timeline, at: float) -> None:
    plant.alarm("V-201.POS.DEV", at, plant.jitter(50 * MINUTE))
    plant.alarm("V-201.TRAVEL.TMO", at + plant.jitter(45), plant.jitter(45 * MINUTE))
    plant.alarm("TT-201.PV.HI", at + plant.jitter(130, 0.1), plant.jitter(40 * MINUTE))
    plant.alarm("TT-201.PV.HIHI", at + plant.jitter(230, 0.05), plant.jitter(22 * MINUTE))


def _flow_drops(plant: Timeline, at: float) -> None:
    plant.alarm("V-101.POS.DEV", at, plant.jitter(20 * MINUTE))
    plant.alarm("FT-101.PV.LO", at + plant.jitter(25), plant.jitter(18 * MINUTE))
    plant.alarm("P-101.SUCT.LO", at + plant.jitter(60, 0.1), plant.jitter(15 * MINUTE))
    plant.alarm("FT-101.PV.LOLO", at + plant.jitter(100, 0.1), plant.jitter(10 * MINUTE))


def _chatters(plant: Timeline, key: str, at: float, minutes: float) -> None:
    """A signal hovering at its limit: the alarm toggles every few seconds."""
    moment, until = at, at + minutes * MINUTE
    while moment < until:
        active = plant.rng.uniform(2, 6)
        plant.alarm(key, moment, active, unattended=True)
        moment += active + plant.rng.uniform(3, 9)


def _floods(plant: Timeline, at: float, minutes: float = 12, alarms: int = 60) -> None:
    """A power dip: alarms from every area, dense at first and then thinning out."""
    keys = [key for key in POINTS if "SIG" not in key]
    for _ in range(alarms):
        offset = min(plant.rng.expovariate(3 / (minutes * MINUTE)), minutes * MINUTE)
        duration = plant.rng.uniform(1, 9) * MINUTE
        plant.alarm(
            plant.rng.choice(keys), at + offset, duration, ack_after=plant.rng.uniform(60, 900)
        )


# --- scenarios ----------------------------------------------------------------------------


def _normal(plant: Timeline) -> None:
    plant.routine(per_hour=2.5)


def _pump_failure(plant: Timeline) -> None:
    for precursor in (1, 2.6, 4.1, 5.3):
        _pump_degrades(plant, plant.jitter(precursor * HOUR, 0.03))
    _pump_fails(plant, 6.5 * HOUR)
    plant.routine(per_hour=1.5)


def _motor_overload(plant: Timeline) -> None:
    _motor_overloads(plant, 3 * HOUR)
    plant.routine(per_hour=1.5)


def _high_temperature(plant: Timeline) -> None:
    _overheats(plant, 2 * HOUR)
    for swing in range(6):  # the controller hunts around the limit afterwards
        plant.alarm("TT-201.PV.HI", 3.5 * HOUR + swing * plant.jitter(8 * MINUTE, 0.05), 150)
    plant.routine(per_hour=1.5)


def _low_flow(plant: Timeline) -> None:
    for moment in (1.5, 3.2, 4.8):
        _flow_drops(plant, plant.jitter(moment * HOUR, 0.02))
    plant.routine(per_hour=1.5)


def _alarm_flood(plant: Timeline) -> None:
    _floods(plant, 4 * HOUR)
    plant.routine(per_hour=2)


def _chattering(plant: Timeline) -> None:
    _chatters(plant, "T-301.LVL.HI", 2 * HOUR, 8)
    _chatters(plant, "T-301.LVL.HI", 5 * HOUR, 3)
    plant.routine(per_hour=2)


def _standing(plant: Timeline) -> None:
    plant.alarm("P-402.SEAL.LEAK", 2 * HOUR, None, unattended=True)
    plant.alarm("V-301.POS.DEV", 5 * HOUR, 26 * HOUR)
    plant.routine(per_hour=1.5)


def _maintenance(plant: Timeline) -> None:
    """Three standing alarms that differ only in what the log says about them."""
    plant.alarm(
        "P-402.SEAL.LEAK", 2 * HOUR, None, unattended=True, inhibits=Inhibits(suppressed=True)
    )
    plant.alarm("V-301.POS.DEV", 5 * HOUR, 26 * HOUR)
    plant.alarm("T-302.LVL.LO", 6 * HOUR, 27 * HOUR, inhibits=Inhibits(suppressed=False))
    plant.routine(per_hour=1.5)


def _related_events(plant: Timeline) -> None:
    for precursor in (1, 2.5, 4):
        _pump_degrades(plant, plant.jitter(precursor * HOUR, 0.03))
    _pump_fails(plant, 6 * HOUR)
    plant.alarm("T-201.LVL.LO", 6 * HOUR + 170, 30 * MINUTE)
    plant.alarm("PT-201.PV.LO", 6 * HOUR + 185, 30 * MINUTE)
    plant.alarm("PT-201.PV.LOLO", 6 * HOUR + 200, 25 * MINUTE)
    _motor_overloads(plant, 8 * HOUR)
    plant.routine(per_hour=1.5)


def _plant_week(plant: Timeline) -> None:
    """Seven days with every situation, for demonstrations and the sample data."""
    day = 24 * HOUR
    for moment in (0.35, 1.2, 2.45, 3.1, 3.8, 4.7, 5.15, 5.9):
        _pump_degrades(plant, plant.jitter(moment * day, 0.005))
    _flow_drops(plant, 0.8 * day)
    _overheats(plant, 1.55 * day)
    _chatters(plant, "T-301.LVL.HI", 2.1 * day, 9)
    plant.alarm("P-402.SEAL.LEAK", 2.3 * day, None, unattended=True)
    _motor_overloads(plant, 3.4 * day)
    plant.alarm("V-301.POS.DEV", 3.6 * day, 31 * HOUR)
    _flow_drops(plant, 4.2 * day)
    _floods(plant, 4.55 * day)
    _chatters(plant, "PT-401.PV.LO", 5.4 * day, 4)
    for swing in range(7):
        plant.alarm("TT-201.PV.HI", 5.7 * day + swing * 7.5 * MINUTE, 140)
    _pump_fails(plant, 6.3 * day)
    _floods(plant, 6.3 * day + 4 * MINUTE, minutes=15, alarms=45)
    plant.routine(per_hour=2)


SCENARIOS: dict[str, Scenario] = {
    scenario.key: scenario
    for scenario in (
        Scenario(
            "normal",
            "Normal operation",
            "A calm day with a few unrelated alarms per hour. Nothing should be detected.",
            24,
            _normal,
        ),
        Scenario(
            "pump_failure",
            "Pump failure",
            "Intake pump A shows low suction and vibration several times, then trips and flow "
            "is lost.",
            9,
            _pump_failure,
            frozenset({Found.BURST}),
        ),
        Scenario(
            "motor_overload",
            "Motor overload",
            "Current and winding temperature of a distribution pump motor rise until it trips.",
            6,
            _motor_overload,
            frozenset({Found.THRESHOLD}),
        ),
        Scenario(
            "high_temperature",
            "High temperature",
            "The cooling valve sticks, the reaction tank overheats, and the temperature alarm "
            "keeps returning afterwards.",
            6,
            _high_temperature,
            frozenset({Found.REPEATED}),
        ),
        Scenario(
            "low_flow",
            "Low flow",
            "The intake valve drifts closed three times and starves the intake pump.",
            7,
            _low_flow,
        ),
        Scenario(
            "alarm_flood",
            "Alarm flood",
            "A power dip raises dozens of alarms in all areas within minutes.",
            8,
            _alarm_flood,
            frozenset({Found.ALARM_FLOOD, Found.BURST, Found.THRESHOLD}),
        ),
        Scenario(
            "chattering",
            "Chattering alarm",
            "A tank level hovers at its limit, so its alarm toggles every few seconds.",
            8,
            _chattering,
            frozenset({Found.CHATTERING, Found.ALARM_FLOOD}),
        ),
        Scenario(
            "standing",
            "Standing alarm",
            "A seal leak alarm is never cleared and a valve deviation lasts longer than a day.",
            36,
            _standing,
            frozenset({Found.STANDING}),
        ),
        Scenario(
            "related_events",
            "Multiple related events",
            "A pump failure spreads to the treatment area, followed by a motor overload in "
            "distribution.",
            10,
            _related_events,
            frozenset({Found.BURST}),
        ),
        Scenario(
            "plant_week",
            "Plant week",
            "Seven days that contain every situation above. Best for exploring the dashboard.",
            168,
            _plant_week,
            frozenset(
                {
                    Found.ALARM_FLOOD,
                    Found.CHATTERING,
                    Found.STANDING,
                    Found.REPEATED,
                    Found.BURST,
                    Found.THRESHOLD,
                }
            ),
        ),
        Scenario(
            "maintenance",
            "Standing alarm under maintenance",
            "Three alarms stand for more than a day. The log marks one as suppressed and one as "
            "not suppressed, and says nothing about the third.",
            36,
            _maintenance,
            frozenset({Found.STANDING}),
        ),
    )
}


def get_scenario(key: str) -> Scenario:
    try:
        return SCENARIOS[key]
    except KeyError:
        raise InputError(f'There is no scenario called "{key}".') from None
