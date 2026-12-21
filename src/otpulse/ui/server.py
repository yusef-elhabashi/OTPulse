"""The web server: sign-in gate, security headers and the Streamlit dashboard."""

from __future__ import annotations

import os
import socket
import threading
import webbrowser
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from typing import Any

import uvicorn
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from otpulse.config import DEFAULT_PORT, get_config
from otpulse.errors import ConfigurationError
from otpulse.ui.auth_pages import ROUTES
from otpulse.ui.runtime import SESSION_COOKIE, get_application

_PUBLIC = ("/auth/", "/static/", "/_stcore/health")
_DASHBOARD_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    # Streamlit needs inline styles and evaluated scripts. Everything must come from this
    # server, which also guarantees that the dashboard works offline.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
        "connect-src 'self' data: blob:; worker-src 'self' blob:; frame-src 'self'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    ),
}


def session_token(cookie_header: str | None) -> str | None:
    try:
        morsel = SimpleCookie(cookie_header or "").get(SESSION_COOKIE)
    except CookieError:
        return None
    return morsel.value if morsel else None


class SecurityMiddleware:
    """Let only signed-in users past the public paths, and add security headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        if not path.startswith(_PUBLIC):
            token = session_token(Headers(scope=scope).get("cookie"))
            actor = await run_in_threadpool(get_application().auth.resume, token)
            if actor is None or actor.must_change_password:
                target = "/auth/sign-in" if actor is None else "/auth/password"
                await self._refuse(scope, receive, send, target)
                return
        await self.app(scope, receive, self._with_headers(send))

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, target: str) -> None:
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 4401, "reason": "Sign in first"})
        elif "text/html" in Headers(scope=scope).get("accept", ""):
            await RedirectResponse(target, status_code=303)(scope, receive, send)
        else:
            await PlainTextResponse("Sign in first", status_code=401)(scope, receive, send)

    @staticmethod
    def _with_headers(send: Send) -> Send:
        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _DASHBOARD_HEADERS.items():
                    headers.setdefault(name, value)
            await send(message)

        return wrapped


def create_app() -> Any:
    """Build the ASGI application."""
    import streamlit as st

    allowed = ["localhost", "127.0.0.1", *get_config().allowed_hosts]
    return st.App(
        Path(__file__).parent / "main.py",
        routes=ROUTES,
        middleware=[
            # Refusing unknown host names stops DNS rebinding attacks on the local server.
            Middleware(TrustedHostMiddleware, allowed_hosts=allowed),
            Middleware(SecurityMiddleware),
        ],
    )


def _require_free_port(address: str, port: int) -> None:
    """Fail before anything claims to be running, or a browser opens another program's page."""
    with socket.socket() as probe:
        try:
            probe.bind((address, port))
        except (OSError, OverflowError) as error:
            raise ConfigurationError(
                f"Port {port} cannot be used ({error}). OTPulse may already be running. "
                f"Otherwise choose another port, for example --port {DEFAULT_PORT + 10}."
            ) from error


def run(port: int, open_browser: bool) -> int:
    """Serve until interrupted. Bound to this computer unless configured otherwise."""
    config = get_config()
    os.environ.setdefault("STREAMLIT_SERVER_MAX_UPLOAD_SIZE", str(config.max_upload_mb))
    _require_free_port(config.bind_address, port)
    get_application()  # migrate and fail early, before the port is opened
    url = f"http://localhost:{port}"
    print(f"OTPulse is running at {url}   (Ctrl+C to stop)", flush=True)
    if open_browser:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    try:
        uvicorn.run(
            create_app(),
            host=config.bind_address,
            port=port,
            log_level="warning",
            access_log=False,
            server_header=False,
        )
    finally:
        get_application().close()
    return 0
