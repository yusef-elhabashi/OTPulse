"""The simulated plant: a small water treatment and pumping station.

Alarm points use instrument letters that operators know (FT flow, PT pressure, TT
temperature, LT level). Limits and priorities are plausible but describe no real site.
"""

from __future__ import annotations

from dataclasses import dataclass

from otpulse.domain.enums import EquipmentType as Type
from otpulse.domain.enums import Priority

INTAKE, TREATMENT, STORAGE, DISTRIBUTION = "Intake", "Treatment", "Storage", "Distribution"


@dataclass(frozen=True, slots=True)
class Asset:
    tag: str
    name: str
    type: Type
    area: str
    parent: str | None = None


@dataclass(frozen=True, slots=True)
class AlarmPoint:
    """One configured alarm of the simulated plant."""

    key: str
    """Short name used by scenarios, such as ``P-101.VIB.HI``."""
    tag: str
    condition: str
    asset: Asset
    priority: Priority
    message: str
    setpoint: float | None = None
    unit: str | None = None


ASSETS: dict[str, Asset] = {
    asset.tag: asset
    for asset in (
        Asset("P-101", "Intake pump A", Type.PUMP, INTAKE),
        Asset("M-101", "Intake pump A motor", Type.MOTOR, INTAKE, "P-101"),
        Asset("P-102", "Intake pump B", Type.PUMP, INTAKE),
        Asset("M-102", "Intake pump B motor", Type.MOTOR, INTAKE, "P-102"),
        Asset("FT-101", "Intake flow", Type.FLOW_SENSOR, INTAKE),
        Asset("V-101", "Intake valve", Type.VALVE, INTAKE),
        Asset("T-201", "Reaction tank", Type.TANK, TREATMENT),
        Asset("TT-201", "Reaction tank temperature", Type.TEMPERATURE_SENSOR, TREATMENT, "T-201"),
        Asset("V-201", "Cooling water valve", Type.VALVE, TREATMENT),
        Asset("PT-201", "Filter inlet pressure", Type.PRESSURE_SENSOR, TREATMENT),
        Asset("T-301", "Clear water tank A", Type.TANK, STORAGE),
        Asset("T-302", "Clear water tank B", Type.TANK, STORAGE),
        Asset("V-301", "Storage inlet valve", Type.VALVE, STORAGE),
        Asset("P-401", "Distribution pump A", Type.PUMP, DISTRIBUTION),
        Asset("M-401", "Distribution pump A motor", Type.MOTOR, DISTRIBUTION, "P-401"),
        Asset("P-402", "Distribution pump B", Type.PUMP, DISTRIBUTION),
        Asset("M-402", "Distribution pump B motor", Type.MOTOR, DISTRIBUTION, "P-402"),
        Asset("FT-401", "Distribution flow", Type.FLOW_SENSOR, DISTRIBUTION),
        Asset("PT-401", "Distribution header pressure", Type.PRESSURE_SENSOR, DISTRIBUTION),
    )
}

_C, _H, _M, _L = Priority.CRITICAL, Priority.HIGH, Priority.MEDIUM, Priority.LOW


def _pump(tag: str) -> list[AlarmPoint]:
    asset = ASSETS[tag]
    return [
        _point(asset, "SUCT", "LO", _M, "Suction pressure low", 0.8, "bar"),
        _point(asset, "VIB", "HI", _M, "Vibration high", 4.5, "mm/s"),
        _point(asset, "VIB", "HIHI", _H, "Vibration very high", 7.1, "mm/s"),
        _point(asset, "SEAL", "LEAK", _L, "Seal leakage detected"),
        _point(asset, "RUN", "TRIP", _C, "Pump tripped"),
    ]


def _motor(tag: str) -> list[AlarmPoint]:
    asset = ASSETS[tag]
    return [
        _point(asset, "CURR", "HI", _M, "Motor current high", 42, "A"),
        _point(asset, "WIND", "HI", _H, "Winding temperature high", 120, "°C"),
        _point(asset, "WIND", "HIHI", _C, "Winding temperature very high", 140, "°C"),
        _point(asset, "OVLD", "TRIP", _C, "Motor overload trip"),
    ]


def _sensor(tag: str, name: str, unit: str, low: float, very_low: float) -> list[AlarmPoint]:
    asset = ASSETS[tag]
    return [
        _point(asset, "PV", "LO", _M, f"{name} low", low, unit),
        _point(asset, "PV", "LOLO", _H, f"{name} very low", very_low, unit),
        _point(asset, "SIG", "FAULT", _L, f"{name} signal fault"),
    ]


def _tank(tag: str) -> list[AlarmPoint]:
    asset = ASSETS[tag]
    return [
        _point(asset, "LVL", "HI", _M, "Level high", 85, "%"),
        _point(asset, "LVL", "HIHI", _C, "Level very high", 95, "%"),
        _point(asset, "LVL", "LO", _H, "Level low", 20, "%"),
    ]


def _valve(tag: str) -> list[AlarmPoint]:
    asset = ASSETS[tag]
    return [
        _point(asset, "POS", "DEV", _M, "Position deviation", 5, "%"),
        _point(asset, "TRAVEL", "TMO", _H, "Valve travel timeout"),
    ]


def _point(
    asset: Asset,
    signal: str,
    condition: str,
    priority: Priority,
    message: str,
    setpoint: float | None = None,
    unit: str | None = None,
) -> AlarmPoint:
    tag = f"{asset.tag}.{signal}"
    return AlarmPoint(
        f"{tag}.{condition}", tag, condition, asset, priority, message, setpoint, unit
    )


POINTS: dict[str, AlarmPoint] = {
    point.key: point
    for point in (
        *(item for tag in ("P-101", "P-102", "P-401", "P-402") for item in _pump(tag)),
        *(item for tag in ("M-101", "M-102", "M-401", "M-402") for item in _motor(tag)),
        *(item for tag in ("V-101", "V-201", "V-301") for item in _valve(tag)),
        *(item for tag in ("T-201", "T-301", "T-302") for item in _tank(tag)),
        *_sensor("FT-101", "Intake flow", "m³/h", 180, 120),
        *_sensor("FT-401", "Distribution flow", "m³/h", 160, 100),
        *_sensor("PT-201", "Filter inlet pressure", "bar", 1.5, 1.0),
        *_sensor("PT-401", "Header pressure", "bar", 4.0, 3.2),
        _point(ASSETS["TT-201"], "PV", "HI", _H, "Reaction temperature high", 65, "°C"),
        _point(ASSETS["TT-201"], "PV", "HIHI", _C, "Reaction temperature very high", 75, "°C"),
        _point(ASSETS["TT-201"], "SIG", "FAULT", _L, "Temperature signal fault"),
    )
}

ROUTINE_POINTS: tuple[str, ...] = tuple(
    key
    for key, point in POINTS.items()
    if point.priority is not Priority.CRITICAL and point.condition not in ("HIHI", "LOLO")
)
"""Alarms that also occur now and then while the plant runs normally."""
