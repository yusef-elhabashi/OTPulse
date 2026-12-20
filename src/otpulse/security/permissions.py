"""What each role may do. The application service checks this, not the user interface."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from otpulse.domain.enums import Role


class Permission(StrEnum):
    VIEW = "VIEW"
    CREATE_REPORTS = "CREATE_REPORTS"
    IMPORT_DATA = "IMPORT_DATA"
    RUN_ANALYSIS = "RUN_ANALYSIS"
    RUN_SIMULATION = "RUN_SIMULATION"
    EDIT_EQUIPMENT = "EDIT_EQUIPMENT"
    EDIT_THRESHOLDS = "EDIT_THRESHOLDS"
    MANAGE_USERS = "MANAGE_USERS"
    MANAGE_SYSTEM = "MANAGE_SYSTEM"

    @property
    def label(self) -> str:
        return {
            "VIEW": "View dashboards and results",
            "CREATE_REPORTS": "Create reports",
            "IMPORT_DATA": "Import alarm logs",
            "RUN_ANALYSIS": "Run the analysis",
            "RUN_SIMULATION": "Run simulations and delete simulated data",
            "EDIT_EQUIPMENT": "Edit the equipment registry",
            "EDIT_THRESHOLDS": "Change thresholds and rules",
            "MANAGE_USERS": "Manage users and sessions, read the audit trail",
            "MANAGE_SYSTEM": "Display, backup and OPC UA settings, delete imported data",
        }[self]


_VIEWER = frozenset({Permission.VIEW, Permission.CREATE_REPORTS})
_ENGINEER = _VIEWER | {
    Permission.IMPORT_DATA,
    Permission.RUN_ANALYSIS,
    Permission.RUN_SIMULATION,
    Permission.EDIT_EQUIPMENT,
    Permission.EDIT_THRESHOLDS,
}
ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: _VIEWER,
    Role.ENGINEER: _ENGINEER,
    Role.ADMINISTRATOR: frozenset(Permission),
}


@dataclass(frozen=True, slots=True)
class Actor:
    """The person on whose behalf an action runs."""

    user_id: int | None
    username: str
    display_name: str
    role: Role
    must_change_password: bool = False

    def can(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS[self.role]


LOCAL_OPERATOR = Actor(None, "command-line", "Command line", Role.ADMINISTRATOR)
"""Used by the command line, whose user can already read and write the database file."""
