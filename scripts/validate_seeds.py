"""Check the potential root cause candidates over many seeds, not only the one of the samples.

    .venv\\Scripts\\python.exe scripts\\validate_seeds.py [first] [last] [scenario ...]

Without arguments: seeds 1 to 200 of every scenario, and calm days with more everyday alarms than
usual. Prints a Markdown table and every failing seed. No file is changed and no database is used,
so the correlation engine gets the events directly. The exit code is 1 when a seed fails.
"""

from __future__ import annotations

import dataclasses
import os
import sys
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.validate_scenarios import CASES

from otpulse.correlation.engine import correlate
from otpulse.correlation.params import CorrelationParams
from otpulse.domain.enums import CorrelationMethod
from otpulse.domain.events import EventView
from otpulse.domain.records import CanonicalRecord
from otpulse.domain.state_machine import StateRecord, replay
from otpulse.simulator.scenarios import SCENARIOS, Scenario

START = datetime(2026, 1, 5, tzinfo=UTC)
INCIDENTS = {case.key: case.incident for case in CASES}
GROUPS = {case.key: case.group for case in CASES}
"""Scenarios with a real incident that is normally too weak to be named. Naming it is right."""
CALM_RATES = (5.0, 10.0)
"""Everyday alarms per hour. The scenario for normal operation has 2.5."""
KEYS = (*INCIDENTS, *(f"normal@{rate:g}" for rate in CALM_RATES))


@dataclasses.dataclass(frozen=True)
class Candidate:
    alarms: tuple[str, ...]
    """The named alarm first."""
    strength: float
    metrics: dict[str, object]


@dataclasses.dataclass(frozen=True)
class Outcome:
    key: str
    seed: int
    candidates: tuple[Candidate, ...]
    """Best first."""

    @property
    def problem(self) -> str:
        """What is wrong, or nothing."""
        incident = INCIDENTS.get(self.key, ())
        if not incident:
            wrong = [item for item in self.candidates if item.alarms[0] != GROUPS.get(self.key)]
            return "false candidate" if wrong else ""
        if not self.candidates:
            return "incident not named"
        best = self.candidates[0].alarms
        if incident[-1] not in best or incident[0] not in best:
            return "incident not ranked first"
        return "" if best[0] == incident[0] else "another alarm leads the incident"


def scenario_of(key: str) -> Scenario:
    """A scenario, or ``normal@5`` for a calm day with 5 everyday alarms per hour."""
    name, _, rate = key.partition("@")
    scenario = SCENARIOS[name]
    if not rate:
        return scenario
    return dataclasses.replace(
        scenario, key=key, build=lambda plant: plant.routine(per_hour=float(rate))
    )


def events_of(records: Iterable[CanonicalRecord]) -> list[EventView]:
    """The alarm events that an import of ``records`` would store."""
    ids: dict[tuple[str, ...], int] = {}

    def number(*name: str) -> int:
        return ids.setdefault(name, len(ids) + 1)

    histories: dict[tuple[str, str], list[CanonicalRecord]] = defaultdict(list)
    for record in records:
        histories[record.tag, record.condition].append(record)
    events = []
    for (tag, condition), history in histories.items():
        first = history[0]
        parent = first.parent_equipment
        occurrences, _ = replay(
            StateRecord(str(index), item.action, item.occurred_at, None, None, item.inhibits)
            for index, item in enumerate(history)
        )
        events += [
            EventView(
                event_id=0,
                definition_id=number("alarm", tag, condition),
                tag=tag,
                condition=condition,
                description=first.message,
                equipment_id=number("equipment", first.equipment),
                equipment=first.equipment,
                parent_equipment_id=number("equipment", parent) if parent else None,
                area_id=number("area", first.area),
                area=first.area,
                priority=first.priority,
                state=item.state,
                activated_at=item.activated_at,
                acknowledged_at=item.acknowledged_at,
                cleared_at=item.cleared_at,
                inhibits=item.inhibits,
            )
            for item in occurrences
        ]
    events.sort(key=lambda item: (item.activated_at, item.definition_id))
    return [dataclasses.replace(item, event_id=n) for n, item in enumerate(events, start=1)]


def check(key: str, seed: int, params: CorrelationParams | None = None) -> Outcome:
    scenario = scenario_of(key)
    events = events_of(scenario.generate(seed, START))
    found = correlate(
        events, START + timedelta(hours=scenario.hours), params or CorrelationParams()
    )
    names = {event.event_id: event.alarm for event in events}
    chosen = [item for item in found if item.method is CorrelationMethod.CAUSAL_CANDIDATE]
    chosen.sort(key=lambda item: item.metrics["rank"])
    return Outcome(
        key,
        seed,
        tuple(
            Candidate(
                tuple(names[member.event_id] for member in item.members),
                item.strength,
                item.metrics,
            )
            for item in chosen
        ),
    )


def _check(task: tuple[str, int]) -> Outcome:
    return check(*task)


def main() -> int:
    numbers = [int(item) for item in sys.argv[1:] if item.isdigit()]
    first, last = (numbers + [1, 200][len(numbers) :])[:2]
    keys = [item for item in sys.argv[1:] if not item.isdigit()] or KEYS
    failed: list[Outcome] = []
    print("| Scenario | Seeds | Expected | As expected | Failing |")
    print("|---|---:|---|---:|---:|")
    with ProcessPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) - 1)) as pool:
        for key in keys:
            tasks = [(key, seed) for seed in range(first, last + 1)]
            wrong = [item for item in pool.map(_check, tasks, chunksize=8) if item.problem]
            failed += wrong
            incident = INCIDENTS.get(key)
            wanted = f"{incident[0]} first" if incident else "no candidate"
            if GROUPS.get(key):
                wanted = f"none, or {GROUPS[key]} first"
            print(
                f"| {key} | {len(tasks)} | {wanted} | {len(tasks) - len(wrong)} | {len(wrong)} |",
                flush=True,
            )
    for item in failed:
        best = item.candidates[0] if item.candidates else Candidate((), 0, {})
        print(
            f"\n{item.key}, seed {item.seed}: {item.problem}. Best: {', '.join(best.alarms) or '–'}"
            f" (strength {best.strength:.3f})",
            end="",
        )
    print()
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
