"""A full case walked through the state model using only legal, audited steps."""

from conftest import C8, COORD, OM, TECH
from fieldticket.workflow import Status

S = Status


def step(wf, case_id, to_status, actor, **kw):
    current = wf.cases.get(case_id)
    return wf.transition(case_id, to_status, actor, expected_version=current.version, **kw)


def test_warranty_and_exception_path_to_paid(wf, case):
    cid = case.case_id
    step(wf, cid, S.EXTRACTING, C8)
    step(wf, cid, S.AI_DRAFTED, C8)
    step(wf, cid, S.AWAITING_COORDINATOR_REVIEW, C8)
    step(wf, cid, S.PENDING_CLARIFICATION, COORD, reason="serial number unreadable")
    step(wf, cid, S.AWAITING_COORDINATOR_REVIEW, TECH, reason="re-took nameplate photo")
    step(wf, cid, S.COORDINATOR_REVIEWED, COORD)
    step(wf, cid, S.HELD_REFRIGERANT_DATA, C8, reason="R-410A work, quantity blank")
    step(wf, cid, S.COORDINATOR_REVIEWED, TECH, reason="confirmed 2.5 lb added")
    step(wf, cid, S.RECONCILING, C8)
    step(wf, cid, S.AWAITING_PARTS_DISPOSITION, C8)
    step(wf, cid, S.WARRANTY_PENDING_OM, COORD)
    warranty = wf.record_approval(cid, OM, subject_type="warranty",
                                  subject_id="finding-1", decision="approve")
    step(wf, cid, S.READY_TO_DRAFT, OM, approval_id=warranty)
    step(wf, cid, S.INVOICE_DRAFTED, C8)
    step(wf, cid, S.EXCEPTION_HELD, C8, reason="labor rate above threshold")
    step(wf, cid, S.AWAITING_INVOICE_APPROVAL, OM, reason="rate confirmed for after-hours call")
    invoice = wf.record_approval(cid, OM, subject_type="invoice",
                                 subject_id="inv-1", decision="approve")
    step(wf, cid, S.APPROVED_FOR_RELEASE, OM, approval_id=invoice)
    step(wf, cid, S.SENT_TO_CLIENT, C8)
    final = step(wf, cid, S.PAID_CLOSED, C8)

    assert final.status == S.PAID_CLOSED.value
    assert wf.audit.verify() == []

    events = wf.audit.events_for_case(cid)
    transitions = [e for e in events if e["type"] == "transition"]
    assert len(transitions) == 18  # one per step() call above
    # T-13 (NFR-11) at state-machine level: the step into APPROVED_FOR_RELEASE carries a
    # named human approval, and SENT_TO_CLIENT comes right after it.
    release = next(e for e in transitions if e["payload"]["to"] == "APPROVED_FOR_RELEASE")
    assert release["actor_role"] == "operations_manager"
    assert release["payload"]["approval_id"] == invoice
    sent_index = next(i for i, e in enumerate(transitions) if e["payload"]["to"] == "SENT_TO_CLIENT")
    assert transitions[sent_index - 1] is release


def test_dispute_reopens_into_coordinator_review(wf, conn, case):
    """FR-14 / PR-15 at state-machine level: a dispute goes back through review and
    must pass the same invoice approval gate again."""
    from conftest import force_status

    cid = case.case_id
    force_status(conn, cid, S.SENT_TO_CLIENT)
    step(wf, cid, S.DISPUTED, C8, reason="client disputed parts line")
    after = step(wf, cid, S.AWAITING_COORDINATOR_REVIEW, C8)
    assert after.status == S.AWAITING_COORDINATOR_REVIEW.value
