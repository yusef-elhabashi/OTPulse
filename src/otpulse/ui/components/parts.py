"""Small HTML parts. Everything that comes from data is escaped here."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from html import escape

import streamlit as st

from otpulse.analytics.formatting import format_kpi
from otpulse.analytics.kpis import Kpi
from otpulse.domain.enums import Priority

GLYPH = {"CRITICAL": "◆", "HIGH": "▲", "MEDIUM": "■", "LOW": "●"}
"""Shapes that repeat the priority colour, so it never depends on colour alone."""


class Html(str):
    """Markup built here from escaped pieces. Plain strings are escaped when shown."""

    __slots__ = ()


@contextmanager
def panel(name: str, title: str = "", note: str = "") -> Iterator[None]:
    """A titled panel. ``name`` must be unique on the page."""
    with st.container(key=f"panel_{name}"):
        if title:
            extra = f"<span>{escape(note)}</span>" if note else ""
            st.html(f'<div class="op-head"><h3>{escape(title)}</h3>{extra}</div>')
        yield


def note(text: str) -> None:
    st.html(f'<p class="op-note">{escape(text)}</p>')


def text(content: str) -> None:
    st.html(f'<p class="op-text">{escape(content)}</p>')


def priority_mark(priority: str) -> Html:
    return Html(
        f'<span class="op-pri {priority.lower()}"><i></i>{escape(Priority(priority).label)}</span>'
    )


def status_dot(state: str, label: str) -> Html:
    """``state`` is ok, warn, bad or off."""
    return Html(f'<span class="op-chip"><span class="op-dot {state}"></span>{escape(label)}</span>')


def facts(items: Iterable[tuple[str, str]], *, narrow: bool = False) -> None:
    """Label and value pairs. Values are escaped unless they are :class:`Html`."""
    body = "".join(
        f"<div><dt>{escape(label)}</dt>"
        f"<dd>{value if isinstance(value, Html) else escape(value)}</dd></div>"
        for label, value in items
    )
    st.html(f'<dl class="op-facts{" narrow" if narrow else ""}">{body}</dl>')


def kpi_card(kpi: Kpi, sub: str = "", state: str = "") -> str:
    value = format_kpi(kpi)
    if kpi.value is None:
        shown = f'<div class="value text">{value}</div>'
        sub = kpi.note
    else:
        shown = f'<div class="value">{value}</div>'
    tip = escape(kpi.note, quote=True)
    return (
        f'<div class="op-kpi {state}" title="{tip}"><div class="label">{escape(kpi.label)}</div>'
        f'{shown}<div class="sub">{escape(sub)}</div></div>'
    )


def kpi_row(cards: Iterable[str]) -> None:
    st.html(f'<div class="op-kpis">{"".join(cards)}</div>')


def empty(title: str, message: str) -> None:
    st.html(f'<div class="op-empty"><h3>{escape(title)}</h3><p>{escape(message)}</p></div>')
