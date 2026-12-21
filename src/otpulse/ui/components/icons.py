"""Line symbols for equipment, after the shapes used on process diagrams."""

from __future__ import annotations

from base64 import b64encode

from otpulse.domain.enums import EquipmentType as Type


def _bubble(letters: str) -> str:
    """An instrument bubble with its function letters, such as FT for a flow transmitter."""
    return (
        '<circle cx="12" cy="12" r="10"/><text x="12" y="15.4" text-anchor="middle" '
        'font-family="Bahnschrift, Segoe UI, sans-serif" font-size="9" font-weight="600" '
        f'fill="#A9B8C6" stroke="none">{letters}</text>'
    )


_SHAPES = {
    Type.PUMP: '<circle cx="12" cy="11" r="8"/><path d="M8.5 6.2 20 11 8.5 15.8M5 21h14"/>',
    Type.MOTOR: '<circle cx="12" cy="12" r="9"/><path d="M8 16V8.5l4 4.5 4-4.5V16"/>',
    Type.TANK: '<path d="M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6"/>'
    '<ellipse cx="12" cy="6" rx="7" ry="3"/><path d="M5 13c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6"/>',
    Type.VALVE: '<path d="M3 8v10l9-5 9 5V8l-9 5zM12 13V6M8 6h8"/>',
    Type.FLOW_SENSOR: _bubble("FT"),
    Type.PRESSURE_SENSOR: _bubble("PT"),
    Type.TEMPERATURE_SENSOR: _bubble("TT"),
    Type.LEVEL_SENSOR: _bubble("LT"),
    Type.OTHER: '<rect x="4" y="4" width="16" height="16" rx="1.5"/><path d="M8 12h8"/>',
}


def svg_image(svg: str, label: str, width: int, height: int) -> str:
    """An SVG as an image tag. Streamlit removes SVG elements from HTML, but keeps images."""
    data = b64encode(svg.encode()).decode()
    return (
        f'<img src="data:image/svg+xml;base64,{data}" alt="{label}" '
        f'width="{width}" height="{height}">'
    )


def equipment_icon(kind: Type, size: int = 22) -> str:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        'stroke="#A9B8C6" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round">'
        f"{_SHAPES[kind]}</svg>"
    )
    return svg_image(svg, kind.label, size, size)
