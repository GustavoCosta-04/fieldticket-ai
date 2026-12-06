"""C8 Workflow Orchestrator + Approval Gate: the guarded case state machine.

The state model is Assignment 2, Section 7.3. Each permitted status change is an edge in
EDGES, and each edge names the Action (from identity.py) the actor must be allowed to
perform. Anything not in EDGES is rejected. This is how the design's main rule is enforced
in code rather than by UI convention: "GenAI proposes, rules permit."

Guarantees provided here:
  * A status change happens only along a listed edge, by an actor whose role permits it.
  * System steps can only be run by system components; human gates only by human roles.
  * Warranty decisions and invoice release need a matching ApprovalRecord made by the same
    human, used once (NFR-11, NFR-12).
  * Every transition writes its audit event in the same database transaction. If the audit
    write fails, the transition is rolled back (PR-17).
  * Every rejected attempt is itself written to the audit log (Section 7.7).
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from . import identity
from .audit import AuditLog
from .cases import CaseStore, WorkOrderCase
from .db import transaction
from .errors import AccessDenied, ApprovalRequired, FieldTicketError, InvalidTransition
from .identity import Action, Actor


class Status(str, Enum):
    SUBMITTED = "SUBMITTED"
    EXTRACTING = "EXTRACTING"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    AI_DRAFTED = "AI_DRAFTED"
    AWAITING_COORDINATOR_REVIEW = "AWAITING_COORDINATOR_REVIEW"
    PENDING_CLARIFICATION = "PENDING_CLARIFICATION"
    COORDINATOR_REVIEWED = "COORDINATOR_REVIEWED"
    HELD_REFRIGERANT_DATA = "HELD_REFRIGERANT_DATA"
    RECONCILING = "RECONCILING"
    AWAITING_PARTS_DISPOSITION = "AWAITING_PARTS_DISPOSITION"
    WARRANTY_PENDING_OM = "WARRANTY_PENDING_OM"
    READY_TO_DRAFT = "READY_TO_DRAFT"
    INVOICE_DRAFTED = "INVOICE_DRAFTED"
    EXCEPTION_HELD = "EXCEPTION_HELD"
    AWAITING_INVOICE_APPROVAL = "AWAITING_INVOICE_APPROVAL"
    APPROVED_FOR_RELEASE = "APPROVED_FOR_RELEASE"
    SENT_TO_CLIENT = "SENT_TO_CLIENT"
    DISPUTED = "DISPUTED"
    PAID_CLOSED = "PAID_CLOSED"


@dataclass(frozen=True)
class Gate:
    """What an edge requires.

    action:     the Action the actor's role must permit.
    approval:   if set, the subject_type of the ApprovalRecord the transition must consume.
    decisions:  which approval decisions satisfy the gate.
    """

    action: Action
    approval: str | None = None
    decisions: frozenset[str] = frozenset({"approve"})


SYSTEM = Gate(Action.RUN_SYSTEM_STEP)

S = Status
EDGES: dict[tuple[Status, Status], Gate] = {
    # Intake and extraction (system steps)
    (S.SUBMITTED, S.EXTRACTING): SYSTEM,
    (S.EXTRACTING, S.AI_DRAFTED): SYSTEM,
    (S.EXTRACTING, S.EXTRACTION_FAILED): SYSTEM,
    (S.EXTRACTION_FAILED, S.AWAITING_COORDINATOR_REVIEW): SYSTEM,  # manual entry, NFR-18
    (S.AI_DRAFTED, S.AWAITING_COORDINATOR_REVIEW): SYSTEM,
    # Coordinator review (FR-03, FR-04)
    (S.AWAITING_COORDINATOR_REVIEW, S.COORDINATOR_REVIEWED): Gate(Action.REVIEW_TICKET),
    (S.AWAITING_COORDINATOR_REVIEW, S.PENDING_CLARIFICATION): Gate(Action.REQUEST_CLARIFICATION),
    (S.PENDING_CLARIFICATION, S.AWAITING_COORDINATOR_REVIEW): Gate(Action.REPLY_CLARIFICATION),
    # Refrigerant hold (FR-08, NFR-13)
    (S.COORDINATOR_REVIEWED, S.HELD_REFRIGERANT_DATA): SYSTEM,
    (S.HELD_REFRIGERANT_DATA, S.COORDINATOR_REVIEWED): Gate(Action.CONFIRM_REFRIGERANT),
    # Reconciliation (FR-05, FR-06)
    (S.COORDINATOR_REVIEWED, S.RECONCILING): SYSTEM,
    (S.RECONCILING, S.AWAITING_PARTS_DISPOSITION): SYSTEM,
    (S.AWAITING_PARTS_DISPOSITION, S.WARRANTY_PENDING_OM): Gate(Action.DISPOSE_FINDINGS),
    (S.AWAITING_PARTS_DISPOSITION, S.READY_TO_DRAFT): Gate(Action.DISPOSE_FINDINGS),
    # Warranty decision: Operations Manager only, approve or deny (FR-07, NFR-12)
    (S.WARRANTY_PENDING_OM, S.READY_TO_DRAFT): Gate(
        Action.APPROVE_WARRANTY, approval="warranty", decisions=frozenset({"approve", "deny"})
    ),
    # Invoice drafting and exceptions (FR-09 to FR-11)
    (S.READY_TO_DRAFT, S.INVOICE_DRAFTED): SYSTEM,
    (S.INVOICE_DRAFTED, S.EXCEPTION_HELD): SYSTEM,
    (S.INVOICE_DRAFTED, S.AWAITING_INVOICE_APPROVAL): SYSTEM,
    (S.EXCEPTION_HELD, S.AWAITING_INVOICE_APPROVAL): Gate(Action.APPROVE_EXCEPTION_INVOICE),
    # Release: every invoice needs a human approval (FR-12, NFR-11)
    (S.AWAITING_INVOICE_APPROVAL, S.APPROVED_FOR_RELEASE): Gate(
        Action.APPROVE_INVOICE, approval="invoice"
    ),
    # Delivery and after (release token check is added with C13 in Phase 6)
    (S.APPROVED_FOR_RELEASE, S.SENT_TO_CLIENT): SYSTEM,
    (S.SENT_TO_CLIENT, S.PAID_CLOSED): SYSTEM,
    (S.SENT_TO_CLIENT, S.DISPUTED): SYSTEM,
    (S.DISPUTED, S.AWAITING_COORDINATOR_REVIEW): SYSTEM,  # FR-14, PR-15
}

# An approval can only be recorded while the case is waiting for that decision.
_APPROVAL_STATUS = {
    "warranty": (Status.WARRANTY_PENDING_OM, Action.APPROVE_WARRANTY),
    "invoice": (Status.AWAITING_INVOICE_APPROVAL, Action.APPROVE_INVOICE),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Workflow:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.cases = CaseStore(conn)
        self.audit = AuditLog(conn)
        # Business-rule conditions on edges, registered by the orchestration policy
        # (service.py). Each returns None if the move is allowed, or the reason it is not.
        self._conditions: dict[tuple[Status, Status], list[Callable[[str, Actor], str | None]]] = {}

    def add_condition(self, edge: tuple[Status, Status], check: Callable[[str, Actor], str | None]) -> None:
        """Attach a rule to one edge. Checked inside transition() for every caller, so a
        rule cannot be skipped by calling the state machine directly."""
        if edge not in EDGES:
            raise ValueError(f"{edge} is not an edge of the state model")
        self._conditions.setdefault(edge, []).append(check)

    # ---- case creation (called by C1 Ticket Intake in Phase 1) -------------------------

    def create_case(
        self,
        actor: Actor,
        *,
        work_order_no: str,
        client_site_id: str,
        side_effects: Callable[[sqlite3.Connection, str], None] | None = None,
    ) -> WorkOrderCase:
        """Create a case in SUBMITTED. side_effects(conn, case_id) runs in the same
        transaction, so documents and the case are stored together or not at all (I-2)."""
        try:
            identity.require(actor, Action.SUBMIT_TICKET)
        except AccessDenied as exc:
            self._log_rejection(None, actor, "create_case", str(exc))
            raise
        with transaction(self.conn):
            case = self.cases.insert(
                work_order_no=work_order_no,
                client_site_id=client_site_id,
                technician_id=actor.actor_id,
                status=Status.SUBMITTED.value,
            )
            self.audit.append(
                case_id=case.case_id,
                event_type="case_created",
                actor=actor,
                payload={"work_order_no": work_order_no, "status": Status.SUBMITTED.value},
            )
            if side_effects is not None:
                side_effects(self.conn, case.case_id)
        return case

    # ---- approvals ----------------------------------------------------------------------

    def record_approval(
        self,
        case_id: str,
        actor: Actor,
        *,
        subject_type: str,
        subject_id: str,
        decision: str,
    ) -> str:
        """Record a human decision on a warranty candidate or invoice. Does not move the case;
        the gated transition consumes the approval."""
        try:
            if subject_type not in _APPROVAL_STATUS:
                raise InvalidTransition(f"unknown approval subject_type {subject_type!r}")
            if decision not in ("approve", "deny"):
                raise InvalidTransition(f"unknown decision {decision!r}")
            needed_status, needed_action = _APPROVAL_STATUS[subject_type]
            if not actor.is_human:
                raise AccessDenied(f"{actor.actor_id} is not a human account and cannot approve")
            identity.require(actor, needed_action)
            case = self.cases.get(case_id)
            if case.status != needed_status.value:
                raise InvalidTransition(
                    f"{subject_type} approval not allowed while case is {case.status}"
                )
        except FieldTicketError as exc:
            self._log_rejection(case_id, actor, f"approve:{subject_type}", str(exc))
            raise

        approval_id = f"ap-{uuid.uuid4().hex[:10]}"
        with transaction(self.conn):
            self.conn.execute(
                """INSERT INTO approvals (approval_id, case_id, subject_type, subject_id,
                                          actor_id, actor_role, decision, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    approval_id,
                    case_id,
                    subject_type,
                    subject_id,
                    actor.actor_id,
                    actor.role.value,
                    decision,
                    _now(),
                ),
            )
            self.audit.append(
                case_id=case_id,
                event_type="approval_recorded",
                actor=actor,
                payload={
                    "approval_id": approval_id,
                    "subject_type": subject_type,
                    "subject_id": subject_id,
                    "decision": decision,
                },
            )
        return approval_id

    # ---- transitions --------------------------------------------------------------------

    def transition(
        self,
        case_id: str,
        to_status: Status,
        actor: Actor,
        *,
        expected_version: int,
        reason: str = "",
        approval_id: str | None = None,
        side_effects: Callable[[sqlite3.Connection], None] | None = None,
    ) -> WorkOrderCase:
        """Move a case along one edge of the state model.

        side_effects, if given, runs inside the same database transaction as the audit event
        and the status change, so related writes (for example, storing extraction candidates)
        commit together with the transition or not at all.
        """
        to_status = Status(to_status)
        case = self.cases.get(case_id)
        from_status = Status(case.status)
        attempted = f"{from_status.value}->{to_status.value}"

        try:
            gate = EDGES.get((from_status, to_status))
            if gate is None:
                raise InvalidTransition(f"{attempted} is not a permitted transition")
            if gate is SYSTEM and actor.is_human:
                raise AccessDenied(f"{attempted} is a system step; humans cannot perform it")
            if gate is not SYSTEM and not actor.is_human:
                raise AccessDenied(f"{attempted} needs a human decision; {actor.actor_id} is not human")
            identity.require(actor, gate.action)
            if gate.approval:
                self._check_approval(case_id, actor, gate, approval_id)
            for check in self._conditions.get((from_status, to_status), []):
                problem = check(case_id, actor)
                if problem:
                    raise InvalidTransition(f"{attempted} not allowed: {problem}")
        except FieldTicketError as exc:
            self._log_rejection(case_id, actor, attempted, str(exc))
            raise

        # Audit first, then the state change, in one transaction (PR-17).
        with transaction(self.conn):
            self.audit.append(
                case_id=case_id,
                event_type="transition",
                actor=actor,
                payload={
                    "from": from_status.value,
                    "to": to_status.value,
                    "reason": reason,
                    "approval_id": approval_id,
                    "from_version": expected_version,
                },
            )
            self.cases.set_status(case_id, to_status.value, expected_version)
            if approval_id:
                self.conn.execute(
                    "UPDATE approvals SET consumed = 1 WHERE approval_id = ?", (approval_id,)
                )
            if side_effects is not None:
                side_effects(self.conn)
        return self.cases.get(case_id)

    def _check_approval(
        self, case_id: str, actor: Actor, gate: Gate, approval_id: str | None
    ) -> None:
        if not approval_id:
            raise ApprovalRequired(f"this transition needs a {gate.approval} ApprovalRecord")
        row = self.conn.execute(
            "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
        ).fetchone()
        if row is None or row["case_id"] != case_id:
            raise ApprovalRequired(f"approval {approval_id} does not exist for this case")
        if row["subject_type"] != gate.approval:
            raise ApprovalRequired(f"approval {approval_id} is not a {gate.approval} approval")
        if row["actor_id"] != actor.actor_id:
            raise ApprovalRequired("an approval can only be used by the person who made it")
        if row["consumed"]:
            raise ApprovalRequired(f"approval {approval_id} has already been used")
        if row["decision"] not in gate.decisions:
            raise ApprovalRequired(f"decision '{row['decision']}' does not permit this transition")

    def _log_rejection(self, case_id: str | None, actor: Actor, attempted: str, reason: str) -> None:
        with transaction(self.conn):
            self.audit.append(
                case_id=case_id,
                event_type="action_rejected",
                actor=actor,
                payload={"attempted": attempted, "reason": reason},
            )
