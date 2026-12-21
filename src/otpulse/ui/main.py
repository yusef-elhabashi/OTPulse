"""Dashboard entry script. Streamlit runs it for every interaction."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import streamlit as st

from otpulse.errors import OTPulseError
from otpulse.security.permissions import Actor
from otpulse.system.settings import DisplaySettings
from otpulse.ui.components.parts import empty
from otpulse.ui.context import Context
from otpulse.ui.pages import (
    alarms,
    analytics,
    equipment,
    imports,
    intelligence,
    overview,
    reports,
    settings,
    timeline,
)
from otpulse.ui.runtime import SESSION_COOKIE, get_application
from otpulse.ui.shell import sidebar, top_bar

logger = logging.getLogger("otpulse.ui")
ASSETS = Path(__file__).parent / "assets"

PAGES: dict[str, tuple[Any, str, str, str]] = {
    "overview": (overview, "Overview", ":material/dashboard:", ""),
    "alarms": (alarms, "Alarm Center", ":material/notifications:", "alarms"),
    "timeline": (timeline, "Event Timeline", ":material/view_timeline:", "timeline"),
    "equipment": (equipment, "Equipment", ":material/precision_manufacturing:", "equipment"),
    "intelligence": (
        intelligence,
        "Intelligence Center",
        ":material/troubleshoot:",
        "intelligence",
    ),
    "analytics": (analytics, "Analytics", ":material/monitoring:", "analytics"),
    "reports": (reports, "Reports", ":material/description:", "reports"),
    "imports": (imports, "Data Imports", ":material/upload_file:", "imports"),
    "settings": (settings, "Settings", ":material/tune:", "settings"),
}
_CONTEXT = "_page_context"


def current_actor() -> Actor | None:
    """The signed-in user. Checked on every run, so ending a session takes effect at once."""
    return get_application().auth.resume(st.context.cookies.get(SESSION_COOKIE))


def _draw(module: Any) -> None:
    ctx: Context = st.session_state[_CONTEXT]
    try:
        module.render(ctx)
    except OTPulseError as error:
        st.error(str(error))
    except Exception:
        logger.exception("Page failed", extra={"page": module.__name__})
        st.error("This page could not be shown. The details are in logs/otpulse.log.")


def main() -> None:
    st.set_page_config(
        page_title="OTPulse",
        page_icon=str(ASSETS / "icon.svg"),
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.html(ASSETS / "style.css")
    actor = current_actor()
    if actor is None:
        empty("Your session has ended", "Sign in again to continue.")
        st.html('<nav class="op-links"><a href="/auth/sign-in" target="_self">Sign in</a></nav>')
        st.stop()
    app = get_application()
    pages = {
        key: st.Page(
            lambda module=module: _draw(module),
            title=title,
            icon=icon,
            url_path=path,
            default=key == "overview",
        )
        for key, (module, title, icon, path) in PAGES.items()
    }
    current = st.navigation(list(pages.values()), position="hidden")
    sidebar(app, actor, pages, current)
    st.session_state[_CONTEXT] = top_bar(
        app, actor, app.settings(DisplaySettings), pages, current.title
    )
    current.run()


main()
