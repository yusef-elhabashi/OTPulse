"""Sign-in, first-time setup and password change.

These are plain server-rendered forms outside the dashboard. The session token travels only in
an HttpOnly, SameSite=Strict cookie, so scripts in the page can never read it, and nobody who
is not signed in receives any part of the dashboard.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from otpulse.errors import AuthenticationError, OTPulseError
from otpulse.ui.runtime import SESSION_COOKIE, get_application
from otpulse.version import __version__

ASSETS = Path(__file__).parent / "assets"
_MAX_BODY = 10_000
_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
}


def _field(
    name: str, label: str, *, kind: str = "text", complete: str, value: str = "", hint: str = ""
) -> str:
    note = f'<span class="hint" id="{name}-hint">{escape(hint)}</span>' if hint else ""
    described = f' aria-describedby="{name}-hint"' if hint else ""
    focus = " autofocus" if name in ("username", "current") else ""
    return (
        f'<label for="{name}">{escape(label)}</label>'
        f'<input id="{name}" name="{name}" type="{kind}" autocomplete="{complete}" '
        f'value="{escape(value, quote=True)}" maxlength="200" required{described}{focus}>{note}'
    )


def _page(title: str, intro: str, fields: str, button: str, error: str = "") -> HTMLResponse:
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · OTPulse</title>
<link rel="stylesheet" href="/auth/style.css"><link rel="icon" href="/auth/icon.svg"></head>
<body><main>
<img src="/auth/logo.svg" alt="OTPulse" width="188" height="40">
<h1>{escape(title)}</h1><p class="intro">{escape(intro)}</p>{alert}
<form method="post">{fields}<button type="submit">{escape(button)}</button></form>
</main><footer>OTPulse {__version__} · Alarm analytics. Not a control or safety system.</footer>
</body></html>"""
    return HTMLResponse(html, status_code=400 if error else 200, headers=_HEADERS)


def _sign_in_page(error: str = "", username: str = "", notice: str = "") -> HTMLResponse:
    return _page(
        "Sign in",
        notice or "Use the account your administrator gave you.",
        _field("username", "Username", complete="username", value=username)
        + _field("password", "Password", kind="password", complete="current-password"),
        "Sign in",
        error,
    )


def _setup_page(error: str = "", username: str = "", display_name: str = "") -> HTMLResponse:
    return _page(
        "Create the administrator account",
        "OTPulse has no default account. The first one manages users and settings.",
        _field("username", "Username", complete="username", value=username)
        + _field("display_name", "Your name", complete="name", value=display_name)
        + _field(
            "password",
            "Password",
            kind="password",
            complete="new-password",
            hint="12 characters or more. Several unrelated words work well.",
        )
        + _field("repeat", "Repeat the password", kind="password", complete="new-password"),
        "Create account",
        error,
    )


def _password_page(error: str = "", forced: bool = False) -> HTMLResponse:
    return _page(
        "Change your password",
        "Your temporary password must be replaced before you continue."
        if forced
        else "You will be asked to sign in again on every device.",
        _field("current", "Current password", kind="password", complete="current-password")
        + _field(
            "password",
            "New password",
            kind="password",
            complete="new-password",
            hint="12 characters or more. Several unrelated words work well.",
        )
        + _field("repeat", "Repeat the new password", kind="password", complete="new-password"),
        "Change password",
        error,
    )


async def _form(request: Request) -> dict[str, str]:
    """Read a small URL-encoded form that this site itself submitted."""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise AuthenticationError("The form was sent from another site.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MAX_BODY:
            raise AuthenticationError("The form is too large.")
    fields = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {name: values[0] for name, values in fields.items()}


def _redirect(target: str) -> RedirectResponse:
    return RedirectResponse(target, status_code=303, headers={"Cache-Control": "no-store"})


def _with_session(request: Request, token: str) -> Response:
    response = _redirect("/")
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=get_application().config.session_max_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        path="/",
    )
    return response


async def sign_in(request: Request) -> Response:
    auth = get_application().auth
    if await run_in_threadpool(auth.needs_setup):
        return _redirect("/auth/setup")
    if request.method == "GET":
        changed = request.query_params.get("changed") == "1"
        return _sign_in_page(
            notice="Password changed. Sign in with the new one." if changed else ""
        )
    username = ""
    try:
        form = await _form(request)
        username = form.get("username", "")
        token, _ = await run_in_threadpool(auth.sign_in, username, form.get("password", ""))
    except OTPulseError as error:
        return _sign_in_page(str(error), username)
    return _with_session(request, token)


async def setup(request: Request) -> Response:
    auth = get_application().auth
    if not await run_in_threadpool(auth.needs_setup):
        return _redirect("/auth/sign-in")
    if request.method == "GET":
        return _setup_page()
    form: dict[str, str] = {}
    try:
        form = await _form(request)
        username, password = form.get("username", ""), form.get("password", "")
        if password != form.get("repeat"):
            raise AuthenticationError("The two passwords differ.")
        await run_in_threadpool(
            auth.create_first_administrator, username, form.get("display_name", ""), password
        )
        token, _ = await run_in_threadpool(auth.sign_in, username, password)
    except OTPulseError as error:
        return _setup_page(str(error), form.get("username", ""), form.get("display_name", ""))
    return _with_session(request, token)


async def change_password(request: Request) -> Response:
    auth = get_application().auth
    actor = await run_in_threadpool(auth.resume, request.cookies.get(SESSION_COOKIE))
    if actor is None:
        return _redirect("/auth/sign-in")
    if request.method == "GET":
        return _password_page(forced=actor.must_change_password)
    try:
        form = await _form(request)
        if form.get("password") != form.get("repeat"):
            raise AuthenticationError("The two new passwords differ.")
        await run_in_threadpool(
            auth.change_password, actor, form.get("current", ""), form.get("password", "")
        )
    except OTPulseError as error:
        return _password_page(str(error), actor.must_change_password)
    response = _redirect("/auth/sign-in?changed=1")
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


async def sign_out(request: Request) -> Response:
    await run_in_threadpool(get_application().auth.sign_out, request.cookies.get(SESSION_COOKIE))
    response = _redirect("/auth/sign-in")
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


async def _asset(request: Request) -> Response:
    name = {"style.css": "auth.css", "logo.svg": "logo.svg", "icon.svg": "icon.svg"}[
        request.url.path.rsplit("/", 1)[1]
    ]
    return FileResponse(ASSETS / name)


ROUTES = [
    Route("/auth/sign-in", sign_in, methods=["GET", "POST"]),
    Route("/auth/setup", setup, methods=["GET", "POST"]),
    Route("/auth/password", change_password, methods=["GET", "POST"]),
    Route("/auth/sign-out", sign_out, methods=["GET"]),
    *(Route(f"/auth/{name}", _asset) for name in ("style.css", "logo.svg", "icon.svg")),
]
