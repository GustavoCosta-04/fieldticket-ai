"""Pipeline tests for Phases 1-6. Test IDs refer to Solution Design Report §8.5."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from fieldticket import invoicing
from fieldticket.documents import DocumentRejected
from fieldticket.errors import AccessDenied, InvalidTransition, NotReady
from fieldticket.facts import ReviewError
from fieldticket.release import ReleaseRejected
from fieldticket.workflow import Status
from pipeline_helpers import (CLIENT, COORD, OM, SAMPLES, TECH, TECH_2, BrokenExtractor, FailingExtractor,
                              bill_all, make_service, review_ok, submit, truth)

S = Status


@pytest.fixture
def svc(tmp_path):
    return make_service(tmp_path)


def events(svc, case_id, kind=None):
    ev = svc.wf.audit.events_for_case(case_id)
    return [e for e in ev if kind is None or e["type"] == kind]


# ---- Phase 1: intake (C1, C2) ---------------------------------------------------------

def test_T01_submission_creates_case_documents_and_audit(svc):
    cid = submit(svc, "T03")
    docs = svc.docs.for_case(cid)
    assert {d.type for d in docs} == {"ticket", "nameplate"}
    assert all(svc.docs.verify(d) for d in docs)  # SHA-256 matches the stored file
    assert events(svc, cid)[0]["type"] == "case_created"
    assert svc.status(cid) is S.AWAITING_COORDINATOR_REVIEW


def test_I2_invalid_upload_creates_no_case(svc):
    with pytest.raises(DocumentRejected):
        svc.submit_ticket(TECH, work_order_no="WO-X", client_site_id="s", ticket_image=b"not an image")
    assert svc.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 0


def test_I1_only_technicians_submit(svc):
    with pytest.raises(AccessDenied):
        svc.submit_ticket(COORD, work_order_no="WO-X", client_site_id="s",
                          ticket_image=(SAMPLES / "T01.png").read_bytes())


def test_registered_documents_cannot_be_modified(svc):
    cid = submit(svc, "T01")
    with pytest.raises(Exception, match="immutable"):
        svc.conn.execute("UPDATE documents SET sha256 = 'x' WHERE case_id = ?", (cid,))


def test_duplicate_ticket_is_flagged_not_merged(svc):
    first = submit(svc, "T01")
    second = submit(svc, "T01")
    assert first != second
    assert events(svc, second, "possible_duplicate")[0]["payload"]["same_image_as"] == [first]


# ---- Phase 2: extraction (C3, C4) -----------------------------------------------------

def test_T02_every_candidate_has_confidence_and_source_reference(svc):
    cid = submit(svc, "T01")
    fields = svc.facts.fields(cid)
    doc_ids = {d.doc_id for d in svc.docs.for_case(cid)}
    assert fields and all(f.source_doc_id in doc_ids and f.region and 0 <= f.ai_confidence <= 100 for f in fields)
    out = events(svc, cid, "ai_extraction_output")[0]["payload"]  # FR-13: AI output is audited
    assert len(out["fields"]) == len(fields)


def test_PR01_unreadable_field_is_stored_as_unreadable_not_guessed(svc):
    cid = submit(svc, "T03")
    serial = svc.facts.field_by_name(cid, "equipment_serial")
    assert serial.state == "unreadable" and serial.value is None


@pytest.mark.parametrize("extractor", [FailingExtractor(), BrokenExtractor()], ids=["timeout", "unexpected-error"])
def test_NFR18_extraction_failure_falls_back_to_manual_entry(tmp_path, extractor):
    svc = make_service(tmp_path, extractor)
    cid = submit(svc, "T01")
    assert svc.status(cid) is S.AWAITING_COORDINATOR_REVIEW
    assert svc.facts.fields(cid) == []
    path = [e["payload"]["to"] for e in events(svc, cid, "transition")]
    assert "EXTRACTION_FAILED" in path
    assert all(svc.docs.verify(d) for d in svc.docs.for_case(cid))  # originals untouched


def test_manual_entry_case_can_be_completed_by_hand(tmp_path):
    svc = make_service(tmp_path, FailingExtractor())
    cid = submit(svc, "T01")
    for name, value in truth("T01").items():
        svc.review_field(COORD, cid, name, "correct", value, "typed from image")
    assert svc.mark_reviewed(COORD, cid) is S.AWAITING_PARTS_DISPOSITION
    assert all(f.origin == "manual" for f in svc.facts.fields(cid))


# ---- Phase 3: coordinator review (C11) -------------------------------------------------

def test_T04_review_blocked_until_flagged_fields_have_a_decision(svc):
    cid = submit(svc, "T03")
    svc.accept_confident_fields(COORD, cid)
    with pytest.raises(NotReady) as exc:
        svc.mark_reviewed(COORD, cid)
    assert any("equipment_serial" in p for p in exc.value.problems)
    assert svc.status(cid) is S.AWAITING_COORDINATOR_REVIEW


def test_PR02_batch_accept_skips_low_confidence_fields(svc):
    cid = submit(svc, "T15")  # messy handwriting: many fields under 80%
    flagged = [f.field_name for f in svc.facts.fields(cid) if f.needs_attention(svc.threshold)]
    assert flagged
    svc.accept_confident_fields(COORD, cid)
    for name in flagged:
        assert svc.facts.field_by_name(cid, name).state == "candidate"


def test_PR14_correction_keeps_ai_value_and_records_who_changed_what(svc):
    cid = submit(svc, "T03")
    svc.review_field(COORD, cid, "equipment_serial", "correct", "5923M08816", "read from nameplate")
    f = svc.facts.field_by_name(cid, "equipment_serial")
    assert (f.state, f.value, f.ai_value) == ("validated", "5923M08816", None)
    action = svc.facts.review_actions(cid)[-1]
    assert (action["actor_id"], action["action"], action["new_value"]) == ("coord-01", "correct", "5923M08816")


def test_unreadable_field_cannot_be_accepted(svc):
    cid = submit(svc, "T03")
    with pytest.raises(ReviewError):
        svc.review_field(COORD, cid, "equipment_serial", "accept")


def test_technician_cannot_review_fields(svc):
    cid = submit(svc, "T01")
    with pytest.raises(AccessDenied):
        svc.review_field(TECH, cid, "client_name", "accept")
    assert events(svc, cid, "action_rejected")


def test_T05_clarification_round_trip_only_by_originating_technician(svc):
    cid = submit(svc, "T03")
    svc.request_clarification(COORD, cid, "Serial is smudged, please send a nameplate photo")
    assert svc.status(cid) is S.PENDING_CLARIFICATION
    with pytest.raises(AccessDenied):
        svc.reply_clarification(TECH_2, cid, "not my ticket")
    svc.reply_clarification(TECH, cid, "photo attached", (SAMPLES / "T03_nameplate.png").read_bytes())
    assert svc.status(cid) is S.AWAITING_COORDINATOR_REVIEW
    assert [d.type for d in svc.docs.for_case(cid)].count("other") == 1


# ---- refrigerant hold (FR-08, NFR-13) --------------------------------------------------

def test_T10_refrigerant_hold_and_release_by_named_person(svc):
    cid = submit(svc, "T04")
    assert review_ok(svc, cid) is S.HELD_REFRIGERANT_DATA
    with pytest.raises(AccessDenied):
        svc.confirm_refrigerant(OM, cid, "1.5")
    with pytest.raises(NotReady):
        svc.confirm_refrigerant(TECH, cid, "")
    assert svc.confirm_refrigerant(TECH, cid, "1.75") is S.AWAITING_PARTS_DISPOSITION
    assert svc.facts.validated_facts(cid)["refrigerant_qty_lb"] == "1.75"
    release = [e for e in events(svc, cid, "transition") if e["payload"]["from"] == "HELD_REFRIGERANT_DATA"][0]
    assert release["actor_id"] == "tech-01"


# ---- Phase 4: reconciliation (C5) ------------------------------------------------------

def test_T06_unknown_part_is_held_until_disposition(svc):
    cid = submit(svc, "T05")
    review_ok(svc, cid)
    unmatched = [f for f in svc.recon.current(cid) if f.kind == "part_unmatched"]
    assert unmatched and unmatched[0].reason_code == "PART_NOT_IN_CATALOG"
    with pytest.raises(NotReady):
        svc.finish_disposition(COORD, cid)
    with pytest.raises(ReviewError, match="unit price"):
        svc.dispose_finding(COORD, cid, unmatched[0].finding_id, "bill")
    svc.dispose_finding(COORD, cid, unmatched[0].finding_id, "exclude", note="returned to truck stock")


def test_confident_misread_is_caught_by_the_catalog_check(svc):
    """T11: the model misreads 0 as O with 91% confidence. Confidence does not flag it,
    but the part number then fails the exact S2 match."""
    cid = submit(svc, "T11")
    review_ok(svc, cid)
    kinds = {f.details["part_number"]: f.kind for f in svc.recon.current(cid) if f.kind.startswith("part")}
    assert kinds["TXV-R41O"] == "part_unmatched"


@pytest.mark.parametrize("ticket,kind,reason", [
    ("T03", "warranty_candidate", "IN_WINDOW"),
    ("T01", "warranty_expired", "OUTSIDE_WINDOW"),
    ("T09", "warranty_needs_data", "NOT_IN_REGISTRY"),
])
def test_T07_warranty_status(svc, ticket, kind, reason):
    cid = submit(svc, ticket)
    review_ok(svc, cid)
    w = [f for f in svc.recon.current(cid) if f.kind.startswith("warranty")]
    assert [(f.kind, f.reason_code) for f in w] == [(kind, reason)]


def test_T16_reconciliation_reads_validated_facts_only(svc):
    cid = submit(svc, "T01")
    assert svc.facts.validated_facts(cid) == {}  # nothing reviewed yet: no facts served
    svc.review_field(COORD, cid, "client_name", "accept")
    assert list(svc.facts.validated_facts(cid)) == ["client_name"]


# ---- warranty decision (FR-07, NFR-12) ---------------------------------------------------

def to_warranty(svc, ticket="T03"):
    cid = submit(svc, ticket)
    review_ok(svc, cid)
    assert bill_all(svc, cid) is S.WARRANTY_PENDING_OM
    return cid


def test_T08_coordinator_cannot_decide_warranty(svc):
    cid = to_warranty(svc)
    with pytest.raises(AccessDenied):
        svc.decide_warranty(COORD, cid, "approve")
    assert svc.status(cid) is S.WARRANTY_PENDING_OM


def test_PR09_coordinator_cannot_skip_the_om_when_a_candidate_exists(svc):
    cid = submit(svc, "T03")
    review_ok(svc, cid)
    for f in svc.recon.current(cid):
        if f.needs_coordinator:
            svc.dispose_finding(COORD, cid, f.finding_id, "bill")
    with pytest.raises(InvalidTransition):
        svc.wf.transition(cid, S.READY_TO_DRAFT, COORD, expected_version=svc.wf.cases.get(cid).version)
    # the policy route sends it to the OM
    assert svc.finish_disposition(COORD, cid) is S.WARRANTY_PENDING_OM


# ---- Phase 5: invoice (C6) ---------------------------------------------------------------

def test_T11_invoice_totals_match_hand_calculated_control_sum(svc):
    cid = submit(svc, "T01")
    review_ok(svc, cid)
    bill_all(svc, cid)
    inv = invoicing.latest(svc.conn, cid)
    # Worked by hand: 4 h x $125 = $500.00; parts 33.40 + 14.90 = $48.30;
    # tax 7% x 48.30 = 3.381 -> $3.38; total $551.68.
    assert (inv["labor_cents"], inv["parts_cents"], inv["tax_cents"], inv["total_cents"]) == (50000, 4830, 338, 55168)
    assert all(line["origin_ref"] for line in inv["lines"])  # NFR-07


@pytest.mark.parametrize("decision,total,credit", [("approve", 25000, 6550), ("deny", 32009, 0)])
def test_warranty_credit_only_after_om_approval(svc, decision, total, credit):
    # T03: 2 h x $125 = $250; parts 2 x $32.75 = $65.50.
    # approve: credit 65.50, tax 0 -> $250.00.  deny: tax 7% x 65.50 = 4.585 -> 4.59 -> $320.09
    cid = to_warranty(svc)
    svc.decide_warranty(OM, cid, decision, "test")
    inv = invoicing.latest(svc.conn, cid)
    assert (inv["total_cents"], inv["warranty_credit_cents"]) == (total, credit)
    if credit:
        assert inv["warranty_credit_ref"].startswith("ap-")


def test_T12_exception_invoice_needs_operations_manager(svc):
    cid = submit(svc, "T06")
    review_ok(svc, cid)
    assert bill_all(svc, cid) is S.EXCEPTION_HELD
    inv = invoicing.latest(svc.conn, cid)
    # 10.5 h x $125 = $1,312.50; 2 x $18.40 = $36.80; tax 2.576 -> 2.58; total $1,351.88
    assert inv["total_cents"] == 135188 and inv["exception_flags"] == ["LABOR_HOURS_ABOVE_THRESHOLD"]
    with pytest.raises(AccessDenied):
        svc.approve_exception(COORD, cid, "looks fine")
    with pytest.raises(InvalidTransition):
        svc.approve_invoice(COORD, cid)
    assert svc.approve_exception(OM, cid, "pre-approved by client") is S.SENT_TO_CLIENT


def test_no_signature_is_an_exception(svc):
    cid = submit(svc, "T08")
    review_ok(svc, cid)
    bill_all(svc, cid)
    assert "NO_CLIENT_SIGNATURE" in invoicing.latest(svc.conn, cid)["exception_flags"]


# ---- Phase 6: release (C13) --------------------------------------------------------------

def routine_to_approval(svc):
    cid = submit(svc, "T01")
    review_ok(svc, cid)
    assert bill_all(svc, cid) is S.AWAITING_INVOICE_APPROVAL
    return cid


def test_T13_logged_human_approval_immediately_precedes_sent_to_client(svc):
    cid = routine_to_approval(svc)
    svc.approve_invoice(COORD, cid)
    path = events(svc, cid, "transition")
    sent = next(i for i, e in enumerate(path) if e["payload"]["to"] == "SENT_TO_CLIENT")
    approved = path[sent - 1]
    assert approved["payload"]["to"] == "APPROVED_FOR_RELEASE" and approved["actor_id"] == "coord-01"
    assert path[sent]["actor_id"] == "C13-erp-adapter"
    assert svc.conn.execute("SELECT COUNT(*) FROM erp_postings WHERE case_id = ?", (cid,)).fetchone()[0] == 1


@pytest.fixture
def approved_but_unposted(svc, monkeypatch):
    """Stop the automatic release so the test can call C13 itself with bad tokens."""
    cid = routine_to_approval(svc)
    monkeypatch.setattr(type(svc), "advance", lambda self, case_id: self.status(case_id))
    svc.approve_invoice(COORD, cid)
    monkeypatch.undo()
    assert svc.status(cid) is S.APPROVED_FOR_RELEASE
    return cid


def test_T14_release_without_token_is_rejected(svc, approved_but_unposted):
    with pytest.raises(ReleaseRejected, match="no release token"):
        svc.post_release(approved_but_unposted, None)
    assert svc.status(approved_but_unposted) is S.APPROVED_FOR_RELEASE


def test_T14_release_with_forged_token_is_rejected(svc, approved_but_unposted):
    with pytest.raises(ReleaseRejected, match="unknown"):
        svc.post_release(approved_but_unposted, "made-up-token")


def test_T14_reused_token_is_rejected(svc, approved_but_unposted):
    cid = approved_but_unposted
    token = svc._issue_release_token(cid)
    svc.post_release(cid, token)
    assert svc.status(cid) is S.SENT_TO_CLIENT
    svc.conn.execute("UPDATE cases SET status = 'APPROVED_FOR_RELEASE' WHERE case_id = ?", (cid,))
    with pytest.raises(ReleaseRejected, match="already used"):
        svc.post_release(cid, token)


def test_T14_expired_token_is_rejected(svc, approved_but_unposted):
    cid = approved_but_unposted
    token = svc._issue_release_token(cid)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    svc.conn.execute("UPDATE release_tokens SET expires_at = ? WHERE token = ?", (past, token))
    with pytest.raises(ReleaseRejected, match="expired"):
        svc.post_release(cid, token)
    assert events(svc, cid, "action_rejected")[-1]["actor_id"] == "C13-erp-adapter"


def test_T14_token_for_another_invoice_is_rejected(svc, approved_but_unposted):
    cid = approved_but_unposted
    token = svc._issue_release_token(cid)
    svc.conn.execute("UPDATE release_tokens SET invoice_id = 'inv-other' WHERE token = ?", (token,))
    with pytest.raises(ReleaseRejected, match="does not match"):
        svc.post_release(cid, token)


# ---- dispute, client view, audit export --------------------------------------------------

def test_T17_dispute_reopens_and_passes_the_same_gate_again(svc):
    cid = routine_to_approval(svc)
    svc.approve_invoice(COORD, cid)
    with pytest.raises(AccessDenied):
        svc.dispute(COORD, cid, "not the client")
    assert svc.dispute(CLIENT, cid, "filter was not replaced") is S.AWAITING_COORDINATOR_REVIEW
    assert svc.mark_reviewed(COORD, cid) is S.AWAITING_PARTS_DISPOSITION
    assert bill_all(svc, cid) is S.AWAITING_INVOICE_APPROVAL  # new draft, same approval gate
    first, second = svc.conn.execute(
        "SELECT invoice_id, state FROM invoices WHERE case_id = ? ORDER BY rowid", (cid,)).fetchall()
    assert first["state"] == "sent" and second["state"] == "draft"
    svc.approve_invoice(COORD, cid)
    assert svc.status(cid) is S.SENT_TO_CLIENT


def test_client_sees_only_sent_invoices(svc):
    cid = routine_to_approval(svc)
    with pytest.raises(AccessDenied):
        svc.case_view(CLIENT, cid)
    svc.approve_invoice(COORD, cid)
    assert svc.case_view(CLIENT, cid)["status"] is S.SENT_TO_CLIENT


def test_technician_sees_only_own_cases(svc):
    cid = submit(svc, "T01")
    assert svc.can_view(TECH, cid) and not svc.can_view(TECH_2, cid)


def test_T18_audit_export_reconstructs_the_case(svc):
    cid = to_warranty(svc)
    svc.decide_warranty(OM, cid, "approve", "in window")
    svc.approve_invoice(COORD, cid)
    with pytest.raises(AccessDenied):
        svc.export_audit(COORD, cid)
    export = svc.export_audit(OM, cid)
    assert export["chain_problems"] == []
    types = [e["type"] for e in export["events"]]
    for needed in ("case_created", "ai_extraction_output", "field_reviewed", "finding_dispositioned",
                   "approval_recorded", "release_token_issued"):
        assert needed in types
    json.dumps(export, default=str)  # exportable


def test_settings_only_by_om_and_audited(svc):
    with pytest.raises(AccessDenied):
        svc.set_setting(COORD, "confidence_threshold", "50")
    svc.set_setting(OM, "confidence_threshold", "90")
    assert svc.threshold == 90
    ev = svc.conn.execute("SELECT payload FROM audit_events WHERE type = 'setting_changed'").fetchone()
    assert json.loads(ev["payload"]) == {"key": "confidence_threshold", "old": "80", "new": "90"}


def test_payment_closes_case(svc):
    cid = routine_to_approval(svc)
    svc.approve_invoice(COORD, cid)
    with pytest.raises(AccessDenied):
        svc.simulate_payment(CLIENT, cid)
    svc.simulate_payment(COORD, cid)
    assert svc.status(cid) is S.PAID_CLOSED
