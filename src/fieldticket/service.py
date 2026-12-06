"""FieldTicketService: the C8 orchestration policy and the one entry point the web UI uses.

Human actions come in through the methods below. After each one, advance() runs the system
steps (extraction, refrigerant check, reconciliation, invoice drafting, release) until the
case reaches the next human gate. Every state change goes through Workflow.transition, so the
role checks, approval checks, and audit rules from Phase 0 apply to all of it.

System actors:
  C1-intake         creates cases and receives client disputes (I-1, I-12)
  C8-orchestrator   runs system transitions
  C13-erp-adapter   posts approved invoices to the mock ERP
  mock-erp          sends the (simulated) payment event
"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from . import identity, invoicing
from .config import DEFAULT_SETTINGS
from .db import transaction
from .documents import DocumentStore, check_upload
from .errors import AccessDenied, CaseNotFound, FieldTicketError, InvalidTransition, NotReady
from .extraction import ExtractionError, Extractor
from .facts import FactStore, ReviewError
from .identity import Action, Actor, Role
from .reconciliation import Reconciler
from .release import ReleaseRejected, check_and_use_token, issue_token, post_to_mock_erp
from .ticket_schema import is_yes, parse_number
from .workflow import Status, Workflow

S = Status
C1 = Actor("C1-intake", Role.SYSTEM)
C8 = Actor("C8-orchestrator", Role.SYSTEM)
C13 = Actor("C13-erp-adapter", Role.SYSTEM)
MOCK_ERP = Actor("mock-erp", Role.SYSTEM)

# C9 Task + Queue Service: each gated status is one open task for these roles (I-5).
QUEUES: dict[Status, tuple[Role, ...]] = {
    S.AWAITING_COORDINATOR_REVIEW: (Role.COORDINATOR,),
    S.PENDING_CLARIFICATION: (Role.TECHNICIAN,),
    S.HELD_REFRIGERANT_DATA: (Role.TECHNICIAN, Role.COORDINATOR),
    S.AWAITING_PARTS_DISPOSITION: (Role.COORDINATOR,),
    S.WARRANTY_PENDING_OM: (Role.OPERATIONS_MANAGER,),
    S.EXCEPTION_HELD: (Role.OPERATIONS_MANAGER,),
    S.AWAITING_INVOICE_APPROVAL: (Role.COORDINATOR, Role.OPERATIONS_MANAGER),
    S.SENT_TO_CLIENT: (Role.CLIENT_AP_VIEWER,),
}

CLIENT_VISIBLE = {S.SENT_TO_CLIENT, S.DISPUTED, S.PAID_CLOSED}


class FieldTicketService:
    def __init__(self, conn: sqlite3.Connection, data_dir: Path, extractor: Extractor) -> None:
        self.conn = conn
        self.wf = Workflow(conn)
        self.docs = DocumentStore(conn, data_dir)
        self.facts = FactStore(conn)
        self.recon = Reconciler(conn)
        self.extractor = extractor
        with transaction(conn):
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value))
        self._register_rules()

    def _register_rules(self) -> None:
        """Business rules attached to state-machine edges. Workflow.transition checks them
        for every caller, so they hold even if someone calls the state machine directly."""
        add = self.wf.add_condition

        def review_complete(case_id: str, actor: Actor) -> str | None:  # PR-02, PR-04
            problems = self.facts.blocking_problems(case_id, self.threshold)
            return "; ".join(problems) if problems else None

        def refrigerant_complete(case_id: str, actor: Actor) -> str | None:  # PR-05
            missing = self.refrigerant_missing(case_id)
            return f"refrigerant data missing: {', '.join(missing)}" if missing else None

        def refrigerant_incomplete(case_id: str, actor: Actor) -> str | None:
            return None if self.refrigerant_missing(case_id) else "refrigerant data is complete"

        def open_coordinator_items(case_id: str) -> list:
            return [f for f in self.recon.current(case_id) if f.needs_coordinator]

        def has_open_candidate(case_id: str) -> bool:
            return any(f.kind == "warranty_candidate" and f.state == "open" for f in self.recon.current(case_id))

        def ready_to_draft(case_id: str, actor: Actor) -> str | None:  # PR-07, PR-09
            if open_coordinator_items(case_id):
                return "findings still need a coordinator decision"
            if has_open_candidate(case_id):
                return "a warranty candidate must go to the Operations Manager"
            return None

        def warranty_route(case_id: str, actor: Actor) -> str | None:
            if open_coordinator_items(case_id):
                return "findings still need a coordinator decision"
            return None if has_open_candidate(case_id) else "there is no warranty candidate"

        def invoice_flags(case_id: str) -> list[str]:
            inv = invoicing.latest(self.conn, case_id)
            return inv["exception_flags"] if inv else []

        def is_exception(case_id: str, actor: Actor) -> str | None:  # PR-11
            return None if invoice_flags(case_id) else "invoice has no exception flags"

        def is_routine(case_id: str, actor: Actor) -> str | None:
            flags = invoice_flags(case_id)
            return f"invoice has exception flags: {', '.join(flags)}" if flags else None

        def exception_needs_om(case_id: str, actor: Actor) -> str | None:  # PR-12
            if invoice_flags(case_id) and actor.role is not Role.OPERATIONS_MANAGER:
                return "an invoice with exception flags can only be approved by the Operations Manager"
            return None

        add((S.AWAITING_COORDINATOR_REVIEW, S.COORDINATOR_REVIEWED), review_complete)
        add((S.COORDINATOR_REVIEWED, S.RECONCILING), refrigerant_complete)
        add((S.COORDINATOR_REVIEWED, S.HELD_REFRIGERANT_DATA), refrigerant_incomplete)
        add((S.HELD_REFRIGERANT_DATA, S.COORDINATOR_REVIEWED), refrigerant_complete)
        add((S.AWAITING_PARTS_DISPOSITION, S.READY_TO_DRAFT), ready_to_draft)
        add((S.AWAITING_PARTS_DISPOSITION, S.WARRANTY_PENDING_OM), warranty_route)
        add((S.INVOICE_DRAFTED, S.EXCEPTION_HELD), is_exception)
        add((S.INVOICE_DRAFTED, S.AWAITING_INVOICE_APPROVAL), is_routine)
        add((S.AWAITING_INVOICE_APPROVAL, S.APPROVED_FOR_RELEASE), exception_needs_om)

    # ---- helpers ------------------------------------------------------------------------

    def settings(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self.conn.execute("SELECT key, value FROM settings")}

    @property
    def threshold(self) -> int:
        return int(float(self.settings()["confidence_threshold"]))

    def status(self, case_id: str) -> Status:
        return Status(self.wf.cases.get(case_id).status)

    def _step(self, case_id: str, to: Status, actor: Actor, **kw: Any):
        return self.wf.transition(case_id, to, actor, expected_version=self.wf.cases.get(case_id).version, **kw)

    def _event(self, case_id: str | None, event_type: str, actor: Actor, payload: dict) -> None:
        with transaction(self.conn):
            self.wf.audit.append(case_id=case_id, event_type=event_type, actor=actor, payload=payload)

    def _guard(self, case_id: str, actor: Actor, what: str, *, action: Action | None = None,
               statuses: tuple[Status, ...] = ()) -> None:
        """Role and status check for actions that are not themselves transitions.
        A failed check is written to the audit log, like a rejected transition."""
        try:
            if action is not None:
                identity.require(actor, action)
            if statuses and self.status(case_id) not in statuses:
                raise InvalidTransition(f"{what} is not possible while the case is {self.status(case_id).value}")
        except FieldTicketError as exc:
            self.wf._log_rejection(case_id, actor, what, str(exc))
            raise

    def _own_case(self, case_id: str, actor: Actor, what: str) -> None:
        if actor.role is Role.TECHNICIAN and self.wf.cases.get(case_id).technician_id != actor.actor_id:
            self.wf._log_rejection(case_id, actor, what, "not the technician who submitted this ticket")
            raise AccessDenied("only the technician who submitted this ticket can do that")

    # ---- intake (C1, C2) ----------------------------------------------------------------

    def submit_ticket(self, actor: Actor, *, work_order_no: str, client_site_id: str,
                      ticket_image: bytes, nameplate_image: bytes | None = None) -> str:
        if not work_order_no.strip() or not client_site_id.strip():
            raise NotReady("work order number and site are required")
        # Validate files before anything is stored, so a bad upload leaves no partial case.
        check_upload(ticket_image)
        if nameplate_image:
            check_upload(nameplate_image)
        written: list[Path] = []

        def store_documents(conn: sqlite3.Connection, case_id: str) -> None:
            for kind, data in (("ticket", ticket_image), ("nameplate", nameplate_image)):
                if data:
                    doc = self.docs.register(case_id, kind, data, actor.actor_id)
                    written.append(self.docs.path(doc))

        try:
            case = self.wf.create_case(actor, work_order_no=work_order_no.strip(),
                                       client_site_id=client_site_id.strip(), side_effects=store_documents)
        except Exception:
            for p in written:  # the transaction rolled back; remove files it had written
                p.unlink(missing_ok=True)
            raise
        sha = hashlib.sha256(ticket_image).hexdigest()
        dupes = [r["case_id"] for r in self.conn.execute(
            "SELECT case_id FROM documents WHERE sha256 = ? AND case_id != ?", (sha, case.case_id))]
        if dupes:  # Section 7.7: flagged, never auto-merged
            self._event(case.case_id, "possible_duplicate", C1, {"same_image_as": dupes})
        self.advance(case.case_id)
        return case.case_id

    # ---- system steps (C8) --------------------------------------------------------------

    def advance(self, case_id: str) -> Status:
        for _ in range(25):
            s = self.status(case_id)
            if s is S.SUBMITTED:
                self._step(case_id, S.EXTRACTING, C8)
            elif s is S.EXTRACTING:
                self._extract(case_id)
            elif s in (S.AI_DRAFTED, S.EXTRACTION_FAILED):
                self._step(case_id, S.AWAITING_COORDINATOR_REVIEW, C8,
                           reason="manual entry" if s is S.EXTRACTION_FAILED else "ready for review")
            elif s is S.COORDINATOR_REVIEWED:
                missing = self.refrigerant_missing(case_id)
                if missing:
                    self._step(case_id, S.HELD_REFRIGERANT_DATA, C8,
                               reason="refrigerant work indicated; missing " + ", ".join(missing))
                else:
                    self._step(case_id, S.RECONCILING, C8)
            elif s is S.RECONCILING:
                facts = self.facts.validated_facts(case_id)
                ids = self.facts.validated_field_ids(case_id)
                self._step(case_id, S.AWAITING_PARTS_DISPOSITION, C8,
                           side_effects=lambda conn: self.recon.run(case_id, facts, ids))
            elif s is S.READY_TO_DRAFT:
                self._draft_invoice(case_id)
            elif s is S.INVOICE_DRAFTED:
                inv = invoicing.latest(self.conn, case_id)
                if inv["exception_flags"]:
                    self._step(case_id, S.EXCEPTION_HELD, C8, reason=", ".join(inv["exception_flags"]))
                else:
                    self._step(case_id, S.AWAITING_INVOICE_APPROVAL, C8)
            elif s is S.APPROVED_FOR_RELEASE:
                token = self._issue_release_token(case_id)
                self.post_release(case_id, token)
            elif s is S.DISPUTED:
                self._step(case_id, S.AWAITING_COORDINATOR_REVIEW, C8, reason="client dispute")
            else:
                return s
        raise RuntimeError(f"case {case_id} did not settle")  # would indicate a loop in the rules

    def _extract(self, case_id: str) -> None:
        try:
            result = self.extractor.extract(self.docs.as_inputs(case_id))
        except ExtractionError as exc:
            self._step(case_id, S.EXTRACTION_FAILED, C8, reason=str(exc))
            return
        except Exception as exc:  # any unexpected extractor fault also falls back to manual entry
            self._step(case_id, S.EXTRACTION_FAILED, C8, reason=f"extractor error: {type(exc).__name__}")
            return
        threshold = self.threshold

        def store(conn: sqlite3.Connection) -> None:
            self.facts.store_candidates(case_id, result)
            # FR-13: the AI candidate output itself is part of the audit record.
            self.wf.audit.append(case_id=case_id, event_type="ai_extraction_output", actor=C8, payload={
                "extractor_version": result.extractor_version,
                "prompt_version": result.prompt_version,
                "flagged": sum(1 for f in result.fields if f.unreadable or f.confidence < threshold),
                "fields": [{"name": f.field_name, "value": f.value, "confidence": f.confidence,
                            "unreadable": f.unreadable, "doc_id": f.doc_id} for f in result.fields],
            })

        self._step(case_id, S.AI_DRAFTED, C8, side_effects=store,
                   reason=f"{len(result.fields)} candidate fields from {result.extractor_version}")

    def refrigerant_missing(self, case_id: str) -> list[str]:
        """PR-05 / NFR-13: refrigerant work needs a validated type and quantity."""
        facts = self.facts.validated_facts(case_id)
        if not is_yes(facts.get("refrigerant_work")):
            return []
        missing = []
        if not facts.get("refrigerant_type"):
            missing.append("refrigerant_type")
        if parse_number(facts.get("refrigerant_qty_lb")) is None:
            missing.append("refrigerant_qty_lb")
        return missing

    def _warranty_approval_id(self, case_id: str) -> str | None:
        row = self.conn.execute(
            """SELECT a.approval_id FROM approvals a JOIN findings f ON f.finding_id = a.subject_id
               WHERE f.case_id = ? AND f.state = 'dispositioned' AND f.disposition = 'approved'
                 AND a.subject_type = 'warranty' AND a.decision = 'approve'
               ORDER BY a.timestamp DESC LIMIT 1""", (case_id,)).fetchone()
        return row["approval_id"] if row else None

    def _draft_invoice(self, case_id: str) -> None:
        draft = invoicing.compose(
            self.facts.validated_facts(case_id), self.facts.validated_field_ids(case_id),
            self.recon.current(case_id), self.settings(), self._warranty_approval_id(case_id))
        self._step(case_id, S.INVOICE_DRAFTED, C8, side_effects=lambda conn: invoicing.save(conn, case_id, draft),
                   reason=f"total {draft.total_cents / 100:.2f}")

    def _invoice_approval_id(self, case_id: str, invoice_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT approval_id FROM approvals WHERE case_id = ? AND subject_type = 'invoice' "
            "AND subject_id = ? AND decision = 'approve' AND consumed = 1 ORDER BY timestamp DESC LIMIT 1",
            (case_id, invoice_id)).fetchone()
        return row["approval_id"] if row else None

    def _issue_release_token(self, case_id: str) -> str:
        inv = invoicing.latest(self.conn, case_id)
        approval_id = self._invoice_approval_id(case_id, inv["invoice_id"])
        if approval_id is None:  # cannot happen through the state machine; checked anyway
            raise ReleaseRejected("no approval record for this invoice")
        with transaction(self.conn):
            token = issue_token(self.conn, inv["invoice_id"], approval_id,
                                int(self.settings()["release_token_ttl_s"]))
            self.wf.audit.append(case_id=case_id, event_type="release_token_issued", actor=C8, payload={
                "invoice_id": inv["invoice_id"], "approval_id": approval_id,
                "token_sha256_prefix": hashlib.sha256(token.encode()).hexdigest()[:12]})
        return token

    def post_release(self, case_id: str, token: str | None) -> None:
        """C13: post the approved invoice to the mock ERP. Rejected without a valid token."""
        inv = invoicing.latest(self.conn, case_id)
        approval_id = self._invoice_approval_id(case_id, inv["invoice_id"]) if inv else None

        def post(conn: sqlite3.Connection) -> None:
            check_and_use_token(conn, token, inv["invoice_id"], approval_id or "")
            post_to_mock_erp(conn, case_id, inv)

        try:
            self._step(case_id, S.SENT_TO_CLIENT, C13, side_effects=post,
                       reason=f"invoice {inv['invoice_id']} posted to mock ERP")
        except ReleaseRejected as exc:
            self.wf._log_rejection(case_id, C13, "post invoice to ERP", str(exc))
            raise

    # ---- Coordinator review (C11) -------------------------------------------------------

    def review_field(self, actor: Actor, case_id: str, field_name: str, action: str,
                     new_value: str | None = None, reason: str = "") -> None:
        self._guard(case_id, actor, f"review {field_name}", action=Action.REVIEW_TICKET,
                    statuses=(S.AWAITING_COORDINATOR_REVIEW,))
        with transaction(self.conn):
            action_id = self.facts.review(case_id, actor, field_name, action, new_value=new_value, reason=reason)
            self.wf.audit.append(case_id=case_id, event_type="field_reviewed", actor=actor, payload={
                "action_id": action_id, "field": field_name, "action": action,
                "new_value": new_value, "reason": reason})

    def accept_confident_fields(self, actor: Actor, case_id: str) -> int:
        """Accept every unflagged candidate in one logged action. Flagged fields are skipped:
        each of those still needs its own decision (PR-02)."""
        self._guard(case_id, actor, "accept high-confidence fields", action=Action.REVIEW_TICKET,
                    statuses=(S.AWAITING_COORDINATOR_REVIEW,))
        threshold = self.threshold
        names = [f.field_name for f in self.facts.fields(case_id)
                 if f.state == "candidate" and not f.needs_attention(threshold)]
        with transaction(self.conn):
            for name in names:
                self.facts.review(case_id, actor, name, "accept",
                                  reason=f"accepted in batch (confidence >= {threshold})")
            self.wf.audit.append(case_id=case_id, event_type="fields_accepted_in_batch", actor=actor,
                                 payload={"fields": names, "threshold": threshold})
        return len(names)

    def request_clarification(self, actor: Actor, case_id: str, note: str) -> None:
        if not note.strip():
            raise NotReady("say what the technician needs to clarify")
        self._step(case_id, S.PENDING_CLARIFICATION, actor, reason=note.strip())

    def reply_clarification(self, actor: Actor, case_id: str, note: str, photo: bytes | None = None) -> None:
        self._own_case(case_id, actor, "reply to clarification")
        if not note.strip() and not photo:
            raise NotReady("add a note or a new photo")
        if photo:
            check_upload(photo)
        written: list[Path] = []

        def store_photo(conn: sqlite3.Connection) -> None:
            if photo:
                doc = self.docs.register(case_id, "other", photo, actor.actor_id)
                written.append(self.docs.path(doc))

        try:
            self._step(case_id, S.AWAITING_COORDINATOR_REVIEW, actor, reason=note.strip() or "new photo",
                       side_effects=store_photo)
        except Exception:
            for p in written:
                p.unlink(missing_ok=True)
            raise

    def mark_reviewed(self, actor: Actor, case_id: str) -> Status:
        self._guard(case_id, actor, "mark ticket reviewed", action=Action.REVIEW_TICKET,
                    statuses=(S.AWAITING_COORDINATOR_REVIEW,))
        problems = self.facts.blocking_problems(case_id, self.threshold)
        if problems:
            self.wf._log_rejection(case_id, actor, "mark ticket reviewed", "; ".join(problems))
            raise NotReady("the ticket still has open items", problems)
        self._step(case_id, S.COORDINATOR_REVIEWED, actor)
        return self.advance(case_id)

    def confirm_refrigerant(self, actor: Actor, case_id: str, qty_lb: str, refrigerant_type: str = "") -> Status:
        self._guard(case_id, actor, "confirm refrigerant data", action=Action.CONFIRM_REFRIGERANT,
                    statuses=(S.HELD_REFRIGERANT_DATA,))
        self._own_case(case_id, actor, "confirm refrigerant data")
        qty = parse_number(qty_lb)
        if qty is None or qty < 0:
            raise NotReady("enter the refrigerant quantity in pounds")
        facts = self.facts.validated_facts(case_id)
        rtype = refrigerant_type.strip() or facts.get("refrigerant_type", "")
        if not rtype:
            raise NotReady("enter the refrigerant type")

        # Record the values first (a logged review action), then release the hold. The
        # release edge re-checks that the refrigerant record is now complete.
        with transaction(self.conn):
            self.facts.review(case_id, actor, "refrigerant_qty_lb", "correct", new_value=f"{qty:g}",
                              reason="confirmed during refrigerant hold (EPA 608)")
            if refrigerant_type.strip():
                self.facts.review(case_id, actor, "refrigerant_type", "correct", new_value=rtype,
                                  reason="confirmed during refrigerant hold (EPA 608)")
            self.wf.audit.append(case_id=case_id, event_type="refrigerant_confirmed", actor=actor,
                                 payload={"refrigerant_type": rtype, "qty_lb": qty})
        self._step(case_id, S.COORDINATOR_REVIEWED, actor, reason=f"refrigerant {rtype} {qty:g} lb confirmed")
        return self.advance(case_id)

    # ---- reconciliation dispositions (C5 + C11) -----------------------------------------

    def dispose_finding(self, actor: Actor, case_id: str, finding_id: str, disposition: str, *,
                        note: str = "", unit_price_cents: int | None = None, qty: float | None = None) -> None:
        self._guard(case_id, actor, "dispose finding", action=Action.DISPOSE_FINDINGS,
                    statuses=(S.AWAITING_PARTS_DISPOSITION,))
        f = self.recon.get(finding_id)
        if f is None or f.case_id != case_id or not f.needs_coordinator:
            raise ReviewError("this finding is not waiting for a coordinator decision")
        allowed = {"part_match": ("bill", "exclude"), "part_unmatched": ("bill", "exclude"),
                   "warranty_needs_data": ("confirm_no_warranty",)}[f.kind]
        if disposition not in allowed:
            raise ReviewError(f"choose one of: {', '.join(allowed)}")
        if disposition == "bill":
            qty = qty if qty is not None else f.qty
            price = unit_price_cents if unit_price_cents is not None else f.unit_price_cents
            if qty is None or qty <= 0:
                raise ReviewError("enter the quantity to bill")
            if price is None or price < 0:
                raise ReviewError("this part is not in the catalog; enter a unit price")
        else:
            if not note.strip():
                raise ReviewError("give a reason")
            price, qty = None, None
        with transaction(self.conn):
            self.recon.set_disposition(finding_id, disposition, note.strip(), price, qty)
            self.wf.audit.append(case_id=case_id, event_type="finding_dispositioned", actor=actor, payload={
                "finding_id": finding_id, "kind": f.kind, "disposition": disposition,
                "unit_price_cents": price, "qty": qty, "note": note.strip()})

    def finish_disposition(self, actor: Actor, case_id: str) -> Status:
        self._guard(case_id, actor, "finish parts and warranty check", action=Action.DISPOSE_FINDINGS,
                    statuses=(S.AWAITING_PARTS_DISPOSITION,))
        findings = self.recon.current(case_id)
        open_items = [f"{f.kind} {f.details.get('part_number', '')}".strip() for f in findings if f.needs_coordinator]
        if open_items:
            raise NotReady("some findings still need a decision", open_items)
        # PR-09: every warranty candidate goes to the Operations Manager.
        if any(f.kind == "warranty_candidate" and f.state == "open" for f in findings):
            self._step(case_id, S.WARRANTY_PENDING_OM, actor, reason="warranty candidate for OM decision")
        else:
            self._step(case_id, S.READY_TO_DRAFT, actor)
        return self.advance(case_id)

    # ---- Operations Manager (C12) -------------------------------------------------------

    def decide_warranty(self, actor: Actor, case_id: str, decision: str, note: str = "") -> Status:
        f = next((x for x in self.recon.current(case_id)
                  if x.kind == "warranty_candidate" and x.state == "open"), None)
        if f is None:
            self._guard(case_id, actor, "decide warranty", statuses=(S.WARRANTY_PENDING_OM,))
            raise ReviewError("no open warranty candidate")
        approval_id = self.wf.record_approval(case_id, actor, subject_type="warranty",
                                              subject_id=f.finding_id, decision=decision)
        self._step(case_id, S.READY_TO_DRAFT, actor, approval_id=approval_id,
                   reason=f"warranty {decision}d" + (f": {note.strip()}" if note.strip() else ""),
                   side_effects=lambda conn: self.recon.set_disposition(
                       f.finding_id, "approved" if decision == "approve" else "denied", note.strip(), None, None))
        return self.advance(case_id)

    def approve_exception(self, actor: Actor, case_id: str, note: str) -> Status:
        """PR-12: an exception invoice is approved by the Operations Manager."""
        if not note.strip():
            raise NotReady("record why this exception is acceptable")
        self._step(case_id, S.AWAITING_INVOICE_APPROVAL, actor, reason=note.strip())
        return self.approve_invoice(actor, case_id)

    def approve_invoice(self, actor: Actor, case_id: str) -> Status:
        self._guard(case_id, actor, "approve invoice", action=Action.APPROVE_INVOICE,
                    statuses=(S.AWAITING_INVOICE_APPROVAL,))
        inv = invoicing.latest(self.conn, case_id)
        if inv["exception_flags"]:
            self._guard(case_id, actor, "approve exception invoice", action=Action.APPROVE_EXCEPTION_INVOICE)
        approval_id = self.wf.record_approval(case_id, actor, subject_type="invoice",
                                              subject_id=inv["invoice_id"], decision="approve")
        self._step(case_id, S.APPROVED_FOR_RELEASE, actor, approval_id=approval_id)
        return self.advance(case_id)

    def set_setting(self, actor: Actor, key: str, value: str) -> None:
        self._guard(None, actor, f"change setting {key}", action=Action.CONFIGURE_THRESHOLD)  # type: ignore[arg-type]
        if key not in DEFAULT_SETTINGS:
            raise ReviewError(f"unknown setting {key}")
        try:
            number = float(value)
        except ValueError:
            raise ReviewError("settings are numbers") from None
        if number < 0 or (key == "confidence_threshold" and number > 100):
            raise ReviewError("value out of range")
        old = self.settings()[key]
        with transaction(self.conn):
            self.conn.execute("UPDATE settings SET value = ? WHERE key = ?", (value.strip(), key))
            self.wf.audit.append(case_id=None, event_type="setting_changed", actor=actor,
                                 payload={"key": key, "old": old, "new": value.strip()})

    def export_audit(self, actor: Actor, case_id: str) -> dict:
        self._guard(case_id, actor, "export audit trail", action=Action.EXPORT_AUDIT)
        head = self.conn.execute("SELECT hash, seq FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
        return {
            "case": dict(self.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()),
            "events": self.wf.audit.events_for_case(case_id),
            "review_actions": self.facts.review_actions(case_id),
            "chain_problems": self.wf.audit.verify(),
            "chain_head": {"seq": head["seq"], "hash": head["hash"]} if head else None,
        }

    # ---- client and ERP events ----------------------------------------------------------

    def dispute(self, actor: Actor, case_id: str, note: str) -> Status:
        self._guard(case_id, actor, "dispute invoice", action=Action.SUBMIT_DISPUTE,
                    statuses=(S.SENT_TO_CLIENT,))
        if not note.strip():
            raise NotReady("describe what is wrong with the invoice")
        self._event(case_id, "dispute_received", actor, {"note": note.strip()})
        self._step(case_id, S.DISPUTED, C1, reason=f"dispute from {actor.actor_id}: {note.strip()}")
        return self.advance(case_id)

    def simulate_payment(self, actor: Actor, case_id: str) -> None:
        """Demo control: stands in for the ERP's payment notification."""
        if actor.role not in (Role.COORDINATOR, Role.OPERATIONS_MANAGER):
            self.wf._log_rejection(case_id, actor, "simulate payment", "staff only")
            raise AccessDenied("only office staff can trigger the simulated payment event")
        self._event(case_id, "simulated_payment_triggered", actor, {})
        self._step(case_id, S.PAID_CLOSED, MOCK_ERP, reason="payment received (simulated ERP event)")

    # ---- read models for the UI ---------------------------------------------------------

    def can_view(self, actor: Actor, case_id: str) -> bool:
        case = self.wf.cases.get(case_id)
        if actor.role is Role.TECHNICIAN:
            return case.technician_id == actor.actor_id
        if actor.role is Role.CLIENT_AP_VIEWER:
            return Status(case.status) in CLIENT_VISIBLE
        return actor.is_human

    def queue(self, actor: Actor) -> list[dict]:
        statuses = [s.value for s, roles in QUEUES.items() if actor.role in roles]
        if not statuses:
            return []
        marks = ",".join("?" * len(statuses))
        rows = self.conn.execute(
            f"SELECT * FROM cases WHERE status IN ({marks}) ORDER BY updated_at", statuses).fetchall()
        return [dict(r) for r in rows if self.can_view(actor, r["case_id"])]

    def all_cases(self, actor: Actor) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM cases ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows if self.can_view(actor, r["case_id"])]

    def case_view(self, actor: Actor, case_id: str) -> dict:
        if not self.can_view(actor, case_id):
            self.wf._log_rejection(case_id, actor, "view case", "not permitted for this role")
            raise AccessDenied("you cannot view this case")
        case = self.wf.cases.get(case_id)
        return {
            "case": case,
            "status": Status(case.status),
            "documents": self.docs.for_case(case_id),
            "fields": self.facts.fields(case_id),
            "threshold": self.threshold,
            "blocking": self.facts.blocking_problems(case_id, self.threshold),
            "findings": self.recon.current(case_id),
            "invoice": invoicing.latest(self.conn, case_id),
            "events": self.wf.audit.events_for_case(case_id),
            "refrigerant_missing": self.refrigerant_missing(case_id)
            if Status(case.status) is S.HELD_REFRIGERANT_DATA else [],
        }


def get_case_or_none(service: FieldTicketService, case_id: str):
    try:
        return service.wf.cases.get(case_id)
    except CaseNotFound:
        return None
