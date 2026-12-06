"""C15 Identity and Access: roles, actors, and the role-to-action permission matrix.

The four human roles come from the stakeholder matrix (Assignment 1, Section 2) and NFR-02.
SYSTEM is the role held by pipeline components (C1, C3, C8, ...). Per Section 8.7 D2, a system
account can never hold a human role, so it can never approve anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .errors import AccessDenied


class Role(str, Enum):
    TECHNICIAN = "technician"
    COORDINATOR = "coordinator"
    OPERATIONS_MANAGER = "operations_manager"
    CLIENT_AP_VIEWER = "client_ap_viewer"
    SYSTEM = "system"


HUMAN_ROLES = frozenset(
    {Role.TECHNICIAN, Role.COORDINATOR, Role.OPERATIONS_MANAGER, Role.CLIENT_AP_VIEWER}
)


class Action(str, Enum):
    # Field Technician
    SUBMIT_TICKET = "submit_ticket"
    REPLY_CLARIFICATION = "reply_clarification"
    CONFIRM_REFRIGERANT = "confirm_refrigerant"
    # Dispatch Coordinator
    REVIEW_TICKET = "review_ticket"
    REQUEST_CLARIFICATION = "request_clarification"
    DISPOSE_FINDINGS = "dispose_findings"
    APPROVE_INVOICE = "approve_invoice"
    # Operations Manager
    APPROVE_WARRANTY = "approve_warranty"
    APPROVE_EXCEPTION_INVOICE = "approve_exception_invoice"
    CONFIGURE_THRESHOLD = "configure_threshold"
    EXPORT_AUDIT = "export_audit"
    # Client AP / Facility Manager
    VIEW_SENT_INVOICE = "view_sent_invoice"
    SUBMIT_DISPUTE = "submit_dispute"
    # Pipeline components only
    RUN_SYSTEM_STEP = "run_system_step"


PERMISSIONS: dict[Role, frozenset[Action]] = {
    Role.TECHNICIAN: frozenset(
        {Action.SUBMIT_TICKET, Action.REPLY_CLARIFICATION, Action.CONFIRM_REFRIGERANT}
    ),
    Role.COORDINATOR: frozenset(
        {
            Action.REVIEW_TICKET,
            Action.REQUEST_CLARIFICATION,
            Action.CONFIRM_REFRIGERANT,
            Action.DISPOSE_FINDINGS,
            Action.APPROVE_INVOICE,
        }
    ),
    Role.OPERATIONS_MANAGER: frozenset(
        {
            Action.APPROVE_WARRANTY,
            Action.APPROVE_EXCEPTION_INVOICE,
            Action.APPROVE_INVOICE,
            Action.CONFIGURE_THRESHOLD,
            Action.EXPORT_AUDIT,
        }
    ),
    Role.CLIENT_AP_VIEWER: frozenset({Action.VIEW_SENT_INVOICE, Action.SUBMIT_DISPUTE}),
    Role.SYSTEM: frozenset({Action.RUN_SYSTEM_STEP}),
}


@dataclass(frozen=True)
class Actor:
    """Someone or something performing an action: a named user or a pipeline component."""

    actor_id: str
    role: Role

    @property
    def is_human(self) -> bool:
        return self.role in HUMAN_ROLES


def is_allowed(actor: Actor, action: Action) -> bool:
    return action in PERMISSIONS.get(actor.role, frozenset())


def require(actor: Actor, action: Action) -> None:
    if not is_allowed(actor, action):
        raise AccessDenied(f"{actor.actor_id} ({actor.role.value}) may not {action.value}")
