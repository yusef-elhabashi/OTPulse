"""Optional, read-only OPC UA client.

Safety properties, each covered by a test:

* Disabled by default, and nothing connects until a person asks for it.
* Connects only to the one configured address. There is no discovery and no scanning.
* Uses only the Read service. This module contains no write, method or subscription call.
* Every operation is bounded by the configured timeout.

Boolean nodes are read as alarm conditions: true means active. Limitations: only the
security policy "None" is supported, so use it on isolated networks or test servers only. See
docs/SECURITY.md.
"""

from __future__ import annotations

import asyncio
import importlib.util
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from otpulse.db.base import utc_now
from otpulse.domain.enums import AlarmAction, Priority
from otpulse.domain.records import CanonicalRecord
from otpulse.errors import ConnectivityError
from otpulse.system.settings import OpcUaSettings


class ConnectionState(StrEnum):
    DISABLED = "DISABLED"
    NOT_INSTALLED = "NOT_INSTALLED"
    NOT_TESTED = "NOT_TESTED"
    REACHABLE = "REACHABLE"
    FAILED = "FAILED"

    @property
    def label(self) -> str:
        return {
            "DISABLED": "Disabled",
            "NOT_INSTALLED": "Client library not installed",
            "NOT_TESTED": "Enabled, not tested yet",
            "REACHABLE": "Last connection succeeded",
            "FAILED": "Last connection failed",
        }[self]


@dataclass(frozen=True, slots=True)
class ConnectionStatus:
    state: ConnectionState
    detail: str = ""
    checked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class NodeReading:
    node_id: str
    name: str
    active: bool
    source_time: datetime


def library_installed() -> bool:
    return importlib.util.find_spec("asyncua") is not None


class OpcUaAdapter:
    """Reads the configured alarm nodes once per request."""

    def __init__(self, settings: OpcUaSettings) -> None:
        self.settings = settings
        self._last: ConnectionStatus | None = None

    def status(self) -> ConnectionStatus:
        """The outcome of the last explicit attempt. Asking for it never connects."""
        if not self.settings.enabled:
            return ConnectionStatus(ConnectionState.DISABLED)
        if not library_installed():
            return ConnectionStatus(
                ConnectionState.NOT_INSTALLED, "Install requirements/opcua.txt to use OPC UA."
            )
        return self._last or ConnectionStatus(ConnectionState.NOT_TESTED)

    def test_connection(self) -> ConnectionStatus:
        """Connect, read the server's clock, disconnect."""
        server_time = self._execute(_read_server_time)
        self._last = ConnectionStatus(
            ConnectionState.REACHABLE, f"Server time {server_time:%Y-%m-%d %H:%M:%S} UTC", utc_now()
        )
        return self._last

    def read_nodes(self) -> list[NodeReading]:
        """Read the current value of every configured node."""
        if not self.settings.node_ids:
            raise ConnectivityError("No alarm nodes are configured.")
        node_ids = self.settings.node_ids
        readings: list[NodeReading] = self._execute(lambda client: _read_nodes(client, node_ids))
        self._last = ConnectionStatus(
            ConnectionState.REACHABLE, f"{len(readings)} nodes read", utc_now()
        )
        return readings

    def _execute(self, operation: Any) -> Any:
        if not self.settings.enabled:
            raise ConnectivityError("OPC UA is disabled. Enable it in the settings first.")
        if not library_installed():
            raise ConnectivityError("The OPC UA client library is not installed.")
        limit = self.settings.timeout_seconds
        try:
            return asyncio.run(
                asyncio.wait_for(_with_client(self.settings.endpoint, limit, operation), limit * 2)
            )
        except ConnectivityError as error:
            self._last = ConnectionStatus(ConnectionState.FAILED, str(error), utc_now())
            raise
        except TimeoutError as error:
            message = f"No answer from the server within {limit:g} seconds."
            self._last = ConnectionStatus(ConnectionState.FAILED, message, utc_now())
            raise ConnectivityError(message) from error
        except Exception as error:  # the library raises many types for network problems
            message = f"The connection failed: {type(error).__name__}."
            self._last = ConnectionStatus(ConnectionState.FAILED, message, utc_now())
            raise ConnectivityError(message) from error


async def _with_client(endpoint: str, limit: float, operation: Any) -> Any:
    from asyncua import Client

    async with Client(url=endpoint, timeout=limit) as client:
        return await operation(client)


async def _read_server_time(client: Any) -> datetime:
    from asyncua import ua

    value = await client.get_node(ua.ObjectIds.Server_ServerStatus_CurrentTime).read_value()
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


async def _read_nodes(client: Any, node_ids: Sequence[str]) -> list[NodeReading]:
    readings = []
    for node_id in node_ids:
        node = client.get_node(node_id)
        data = await node.read_data_value()
        value = data.Value.Value if data.Value else None
        if not isinstance(value, bool):
            raise ConnectivityError(f"Node {node_id} does not hold a true/false value.")
        moment = data.SourceTimestamp or data.ServerTimestamp or utc_now()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        name = (await node.read_browse_name()).Name
        readings.append(NodeReading(node_id, name, value, moment))
    return readings


def readings_to_records(
    readings: Sequence[NodeReading], active_before: Mapping[str, bool]
) -> list[CanonicalRecord]:
    """Convert changes since the previous reading into alarm records.

    ``active_before`` maps alarm tags to whether they were active. OPC UA supplies no
    priority for a plain node, so Medium is used; it can be changed per alarm later.
    """
    return [
        CanonicalRecord(
            occurred_at=reading.source_time,
            tag=reading.name,
            action=AlarmAction.ACTIVATE if reading.active else AlarmAction.CLEAR,
            priority=Priority.MEDIUM,
            message=f"OPC UA node {reading.node_id}",
        )
        for reading in readings
        if reading.active != active_before.get(reading.name, False)
    ]
