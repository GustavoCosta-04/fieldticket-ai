"""The business rules sit on the state machine's edges, so calling Workflow.transition
directly (instead of going through the service) cannot skip them."""

import pytest

from fieldticket.errors import InvalidTransition
from fieldticket.workflow import Status
from pipeline_helpers import COORD, OM, bill_all, make_service, review_ok, submit

S = Status


@pytest.fixture
def svc(tmp_path):
    return make_service(tmp_path)


def direct(svc, cid, to, actor, **kw):
    return svc.wf.transition(cid, to, actor, expected_version=svc.wf.cases.get(cid).version, **kw)


def test_cannot_mark_reviewed_with_flagged_fields_directly(svc):
    cid = submit(svc, "T03")
    with pytest.raises(InvalidTransition, match="equipment_serial"):
        direct(svc, cid, S.COORDINATOR_REVIEWED, COORD)


def test_PR09_cannot_skip_the_om_when_a_warranty_candidate_exists(svc):
    cid = submit(svc, "T03")
    review_ok(svc, cid)
    for f in svc.recon.current(cid):
        if f.needs_coordinator:
            svc.dispose_finding(COORD, cid, f.finding_id, "bill")
    with pytest.raises(InvalidTransition, match="Operations Manager"):
        direct(svc, cid, S.READY_TO_DRAFT, COORD)
    assert svc.finish_disposition(COORD, cid) is S.WARRANTY_PENDING_OM


def test_cannot_leave_parts_check_with_open_findings(svc):
    cid = submit(svc, "T05")
    review_ok(svc, cid)
    with pytest.raises(InvalidTransition, match="coordinator decision"):
        direct(svc, cid, S.READY_TO_DRAFT, COORD)


def test_PR12_coordinator_cannot_approve_an_exception_invoice_directly(svc, monkeypatch):
    cid = submit(svc, "T06")
    review_ok(svc, cid)
    assert bill_all(svc, cid) is S.EXCEPTION_HELD
    # Move to the approval step as the OM would, but stop before the OM approves.
    direct(svc, cid, S.AWAITING_INVOICE_APPROVAL, OM, reason="reviewed")
    inv_id = svc.conn.execute("SELECT invoice_id FROM invoices WHERE case_id = ? AND state = 'draft'",
                              (cid,)).fetchone()[0]
    approval = svc.wf.record_approval(cid, COORD, subject_type="invoice", subject_id=inv_id, decision="approve")
    with pytest.raises(InvalidTransition, match="Operations Manager"):
        direct(svc, cid, S.APPROVED_FOR_RELEASE, COORD, approval_id=approval)
    assert svc.status(cid) is S.AWAITING_INVOICE_APPROVAL
