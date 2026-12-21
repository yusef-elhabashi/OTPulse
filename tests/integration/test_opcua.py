"""The OPC UA adapter against a test server in this process. No PLC is involved."""

from __future__ import annotations

import asyncio
import re
import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import ValidationError

from otpulse.connectivity import opcua
from otpulse.connectivity.opcua import ConnectionState, OpcUaAdapter, readings_to_records
from otpulse.domain.enums import AlarmAction
from otpulse.errors import ConnectivityError
from otpulse.system.settings import OpcUaSettings

pytest.importorskip("asyncua")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="module")
def server() -> Iterator[tuple[str, dict[str, str]]]:
    """A loopback OPC UA server with two boolean nodes and one number."""
    from asyncua import Server

    endpoint = f"opc.tcp://127.0.0.1:{free_port()}/otpulse-test"
    nodes: dict[str, str] = {}
    ready, stop = threading.Event(), threading.Event()

    async def serve() -> None:
        instance = Server()
        await instance.init()
        instance.set_endpoint(endpoint)
        space = await instance.register_namespace("urn:otpulse:test")
        for name, value in (("P-1.VIB", True), ("P-1.TEMP", False), ("P-1.SPEED", 12.5)):
            node = await instance.nodes.objects.add_variable(space, name, value)
            nodes[name] = node.nodeid.to_string()
        async with instance:
            ready.set()
            while not stop.is_set():
                await asyncio.sleep(0.05)

    thread = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
    thread.start()
    assert ready.wait(90), "building the address space is slow on a busy computer"
    yield endpoint, nodes
    stop.set()
    thread.join(10)


def test_it_is_off_by_default_and_refuses_to_connect() -> None:
    adapter = OpcUaAdapter(OpcUaSettings())
    assert adapter.status().state is ConnectionState.DISABLED
    with pytest.raises(ConnectivityError, match="disabled"):
        adapter.test_connection()


def test_enabling_needs_an_explicit_address() -> None:
    with pytest.raises(ValidationError, match="address"):
        OpcUaSettings(enabled=True)
    with pytest.raises(ValidationError, match=r"opc\.tcp"):
        OpcUaSettings(endpoint="http://10.0.0.1")


def test_asking_for_the_status_never_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(opcua, "_with_client", lambda *_: pytest.fail("connected"))
    adapter = OpcUaAdapter(OpcUaSettings(enabled=True, endpoint="opc.tcp://127.0.0.1:1"))
    assert adapter.status().state is ConnectionState.NOT_TESTED


def test_nodes_are_read_and_become_records(server: tuple[str, dict[str, str]]) -> None:
    endpoint, nodes = server
    adapter = OpcUaAdapter(
        OpcUaSettings(
            enabled=True, endpoint=endpoint, node_ids=(nodes["P-1.VIB"], nodes["P-1.TEMP"])
        )
    )
    assert adapter.test_connection().state is ConnectionState.REACHABLE
    readings = adapter.read_nodes()
    assert {item.name: item.active for item in readings} == {"P-1.VIB": True, "P-1.TEMP": False}
    first = readings_to_records(readings, {})
    assert [(item.tag, item.action) for item in first] == [("P-1.VIB", AlarmAction.ACTIVATE)]
    assert readings_to_records(readings, {"P-1.VIB": True}) == [], "only changes are recorded"
    cleared = readings_to_records(readings, {"P-1.VIB": True, "P-1.TEMP": True})
    assert [(item.tag, item.action) for item in cleared] == [("P-1.TEMP", AlarmAction.CLEAR)]


def test_a_node_that_is_not_boolean_is_refused(server: tuple[str, dict[str, str]]) -> None:
    endpoint, nodes = server
    adapter = OpcUaAdapter(
        OpcUaSettings(enabled=True, endpoint=endpoint, node_ids=(nodes["P-1.SPEED"],))
    )
    with pytest.raises(ConnectivityError, match="true/false"):
        adapter.read_nodes()
    assert adapter.status().state is ConnectionState.FAILED


def test_a_silent_server_times_out() -> None:
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        adapter = OpcUaAdapter(
            OpcUaSettings(
                enabled=True,
                endpoint=f"opc.tcp://127.0.0.1:{silent.getsockname()[1]}",
                timeout_seconds=1,
            )
        )
        with pytest.raises(ConnectivityError):
            adapter.test_connection()
    assert adapter.status().state is ConnectionState.FAILED


def test_the_adapter_contains_no_write_or_control_call() -> None:
    source = Path(opcua.__file__).read_text(encoding="utf-8")
    assert re.findall(r"\.(write\w*|set_\w+|call_method|create_subscription)\(", source) == []
