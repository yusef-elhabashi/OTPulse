"""The web server's gate: nobody reaches the dashboard without a session."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from otpulse.config import get_config
from otpulse.domain.enums import Role
from otpulse.security.permissions import LOCAL_OPERATOR
from otpulse.ui import runtime
from otpulse.ui.server import create_app

PASSWORD = "correct horse battery"
HTML = {"accept": "text/html"}


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    """One server for the module, because Streamlit allows one runtime per process."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("OTPULSE_HOME", str(tmp_path_factory.mktemp("server")))
        get_config.cache_clear()
        runtime.get_application.cache_clear()
        with TestClient(
            create_app(), base_url="http://localhost", follow_redirects=False
        ) as browser:
            yield browser


@pytest.fixture
def client(
    server: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    """A browser without cookies and an installation without accounts."""
    monkeypatch.setenv("OTPULSE_HOME", str(tmp_path))
    get_config.cache_clear()
    runtime.get_application.cache_clear()
    server.cookies.clear()
    yield server
    runtime.get_application().close()
    runtime.get_application.cache_clear()
    get_config.cache_clear()


def set_up(client: TestClient) -> None:
    answer = client.post(
        "/auth/setup",
        data={"username": "admin", "display_name": "Ada", "password": PASSWORD, "repeat": PASSWORD},
    )
    assert answer.status_code == 303


def sign_in(client: TestClient, username: str = "admin", password: str = PASSWORD):
    return client.post("/auth/sign-in", data={"username": username, "password": password})


def test_first_start_leads_to_account_creation(client: TestClient) -> None:
    assert client.get("/", headers=HTML).headers["location"] == "/auth/sign-in"
    assert client.get("/auth/sign-in").headers["location"] == "/auth/setup"
    assert "no default account" in client.get("/auth/setup").text
    set_up(client)
    assert client.get("/auth/setup").headers["location"] == "/auth/sign-in"


def test_nothing_but_sign_in_is_reachable_without_a_session(client: TestClient) -> None:
    assert client.get("/alarms", headers=HTML).status_code == 303
    assert client.get("/media/anything").status_code == 401
    assert client.get("/_stcore/host-config").status_code == 401
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/_stcore/stream"):
        pass


def test_the_session_cookie_is_out_of_reach_for_scripts(client: TestClient) -> None:
    set_up(client)
    cookie = sign_in(client).headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    page = client.get("/", headers=HTML)
    assert page.status_code == 200
    assert page.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in page.headers["content-security-policy"]


def test_wrong_password_and_other_sites_are_refused(client: TestClient) -> None:
    set_up(client)
    client.cookies.clear()
    answer = sign_in(client, password="not the password")
    assert answer.status_code == 400
    assert "set-cookie" not in answer.headers
    forged = client.post(
        "/auth/sign-in",
        data={"username": "admin", "password": PASSWORD},
        headers={"origin": "https://evil.example"},
    )
    assert "another site" in forged.text
    assert "set-cookie" not in forged.headers


def test_unknown_host_names_are_refused(client: TestClient) -> None:
    assert client.get("/auth/sign-in", headers={"host": "attacker.example"}).status_code == 400


def test_form_input_is_escaped(client: TestClient) -> None:
    set_up(client)
    answer = sign_in(client, username='"><script>alert(1)</script>')
    assert "<script>" not in answer.text


def test_signing_out_ends_the_session(client: TestClient) -> None:
    set_up(client)
    token = client.cookies[runtime.SESSION_COOKIE]
    client.get("/auth/sign-out")
    client.cookies.set(runtime.SESSION_COOKIE, token)
    assert client.get("/", headers=HTML).status_code == 303


def test_a_temporary_password_must_be_replaced_first(client: TestClient) -> None:
    set_up(client)
    client.cookies.clear()
    temporary, chosen = "temporary phrase 1", "my own long phrase"
    runtime.get_application().create_user(LOCAL_OPERATOR, "eng", "Eng", Role.ENGINEER, temporary)
    sign_in(client, "eng", temporary)
    assert client.get("/", headers=HTML).headers["location"] == "/auth/password"
    form = {"current": temporary, "password": chosen, "repeat": chosen}
    assert client.post("/auth/password", data=form).headers["location"].startswith("/auth/sign-in")
    sign_in(client, "eng", chosen)
    assert client.get("/", headers=HTML).status_code == 200
