"""Shared setup for the pipeline tests (Phases 1-6)."""

from __future__ import annotations

import json
from pathlib import Path

from fieldticket.db import connect
from fieldticket.extraction import ExtractionError, ExtractionResult, SimulatedExtractor
from fieldticket.identity import Actor, Role
from fieldticket.reference import load_reference_data
from fieldticket.service import FieldTicketService
from fieldticket.workflow import Status

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data" / "tickets"

TECH = Actor("tech-01", Role.TECHNICIAN)
TECH_2 = Actor("tech-02", Role.TECHNICIAN)
COORD = Actor("coord-01", Role.COORDINATOR)
OM = Actor("om-01", Role.OPERATIONS_MANAGER)
CLIENT = Actor("client-ap-01", Role.CLIENT_AP_VIEWER)


def truth(ticket: str) -> dict:
    return json.loads((SAMPLES / f"{ticket}.truth.json").read_text(encoding="utf-8"))["fields"]


def make_service(tmp_path: Path, extractor=None) -> FieldTicketService:
    conn = connect(":memory:")
    load_reference_data(conn)
    return FieldTicketService(conn, tmp_path / "uploads", extractor or SimulatedExtractor())


def submit(svc: FieldTicketService, ticket: str, actor: Actor = TECH) -> str:
    plate = SAMPLES / f"{ticket}_nameplate.png"
    return svc.submit_ticket(
        actor, work_order_no=f"WO-{ticket}", client_site_id="site-synthetic",
        ticket_image=(SAMPLES / f"{ticket}.png").read_bytes(),
        nameplate_image=plate.read_bytes() if plate.exists() else None)


def review_ok(svc: FieldTicketService, case_id: str) -> Status:
    """Accept unflagged fields, fix flagged ones from the ground truth, mark reviewed."""
    svc.accept_confident_fields(COORD, case_id)
    gt = truth_for(svc, case_id)
    for f in svc.facts.fields(case_id):
        if f.state in ("candidate", "unreadable"):
            svc.review_field(COORD, case_id, f.field_name, "correct", gt[f.field_name], "checked against image")
    return svc.mark_reviewed(COORD, case_id)


def truth_for(svc: FieldTicketService, case_id: str) -> dict:
    wo = svc.wf.cases.get(case_id).work_order_no  # "WO-Txx"
    return truth(wo.split("-")[1])


def bill_all(svc: FieldTicketService, case_id: str) -> Status:
    for f in svc.recon.current(case_id):
        if f.needs_coordinator:
            if f.kind == "warranty_needs_data":
                svc.dispose_finding(COORD, case_id, f.finding_id, "confirm_no_warranty", note="checked registry")
            else:
                svc.dispose_finding(COORD, case_id, f.finding_id, "bill",
                                    unit_price_cents=None if f.unit_price_cents is not None else 2500)
    return svc.finish_disposition(COORD, case_id)


class FailingExtractor:
    name = "failing"

    def extract(self, documents) -> ExtractionResult:
        raise ExtractionError("simulated provider timeout")


class BrokenExtractor:
    """Raises an unexpected exception type: must still fall back to manual entry."""
    name = "broken"

    def extract(self, documents) -> ExtractionResult:
        raise RuntimeError("bug in extractor")
