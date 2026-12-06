"""C8 guarded state machine.

T-15 (FR-12, NFR-11): no direct jump past a gate.
T-08 / T-09 (FR-07, NFR-12): only the Operations Manager decides on a warranty candidate.
T-20 (PR-17): if the audit write fails, the transition is aborted.
Phase 0 exit criterion: "a scripted transition without an approval record is rejected".
"""

import itertools

import pytest

from conftest import ALL_ACTORS, C8, CLIENT, COORD, COORD_2, OM, TECH, force_status
from fieldticket.audit import AuditLog
from fieldticket.errors import (
    AccessDenied,
    ApprovalRequired,
    AuditWriteError,
    InvalidTransition,
    StaleVersion,
)
from fieldticket.workflow import EDGES, SYSTEM, Status

S = Status


def rejected_events(wf, case_id):
    return [e for e in wf.audit.events_for_case(case_id) if e["type"] == "action_rejected"]


# ---- T-15: nothing outside the state model is possible ---------------------------------

NON_EDGES = [
    (a, b) for a, b in itertools.product(Status, Status) if (a, b) not in EDGES
]


@pytest.mark.parametrize("from_s,to_s", NON_EDGES, ids=[f"{a.value}->{b.value}" for a, b in NON_EDGES])
def test_T15_transitions_outside_the_model_are_rejected_for_every_actor(wf, conn, case, from_s, to_s):
    version = force_status(conn, case.case_id, from_s)
    for actor in ALL_ACTORS:
        with pytest.raises(InvalidTransition):
            wf.transition(case.case_id, to_s, actor, expected_version=version)
    after = wf.cases.get(case.case_id)
    assert (after.status, after.version) == (from_s.value, version)
    assert len(rejected_events(wf, case.case_id)) == len(ALL_ACTORS)


PRE_RELEASE = [s for s in Status if s not in (S.APPROVED_FOR_RELEASE, S.SENT_TO_CLIENT)]


@pytest.mark.parametrize("from_s", PRE_RELEASE, ids=[s.value for s in PRE_RELEASE])
def test_T15_no_status_before_approval_can_jump_to_sent_to_client(wf, conn, case, from_s):
    version = force_status(conn, case.case_id, from_s)
    with pytest.raises(InvalidTransition):
        wf.transition(case.case_id, S.SENT_TO_CLIENT, C8, expected_version=version)
    assert wf.cases.get(case.case_id).status == from_s.value


# ---- who may take each edge ------------------------------------------------------------

SYSTEM_EDGES = [edge for edge, gate in EDGES.items() if gate is SYSTEM]
HUMAN_EDGES = [edge for edge, gate in EDGES.items() if gate is not SYSTEM]


@pytest.mark.parametrize("edge", SYSTEM_EDGES, ids=[f"{a.value}->{b.value}" for a, b in SYSTEM_EDGES])
def test_humans_cannot_perform_system_steps(wf, conn, case, edge):
    from_s, to_s = edge
    version = force_status(conn, case.case_id, from_s)
    for human in (TECH, COORD, OM, CLIENT):
        with pytest.raises(AccessDenied):
            wf.transition(case.case_id, to_s, human, expected_version=version)
    assert wf.cases.get(case.case_id).status == from_s.value


@pytest.mark.parametrize("edge", HUMAN_EDGES, ids=[f"{a.value}->{b.value}" for a, b in HUMAN_EDGES])
def test_system_components_cannot_make_human_decisions(wf, conn, case, edge):
    from_s, to_s = edge
    version = force_status(conn, case.case_id, from_s)
    with pytest.raises(AccessDenied):
        wf.transition(case.case_id, to_s, C8, expected_version=version)
    assert wf.cases.get(case.case_id).status == from_s.value


def test_technician_cannot_mark_ticket_reviewed(wf, conn, case):
    version = force_status(conn, case.case_id, S.AWAITING_COORDINATOR_REVIEW)
    with pytest.raises(AccessDenied):
        wf.transition(case.case_id, S.COORDINATOR_REVIEWED, TECH, expected_version=version)


def test_coordinator_marks_ticket_reviewed_with_named_audit_entry(wf, conn, case):
    """T-04 at state-machine level (FR-03): the status changes only through a logged,
    named Coordinator action."""
    version = force_status(conn, case.case_id, S.AWAITING_COORDINATOR_REVIEW)
    after = wf.transition(case.case_id, S.COORDINATOR_REVIEWED, COORD, expected_version=version)
    assert after.status == S.COORDINATOR_REVIEWED.value
    last = wf.audit.events_for_case(case.case_id)[-1]
    assert last["type"] == "transition"
    assert (last["actor_id"], last["actor_role"]) == ("coord-01", "coordinator")


# ---- T-08 / T-09: warranty decisions -------------------------------------------------

def test_T08_coordinator_cannot_approve_warranty(wf, conn, case):
    version = force_status(conn, case.case_id, S.WARRANTY_PENDING_OM)
    with pytest.raises(AccessDenied):
        wf.record_approval(case.case_id, COORD, subject_type="warranty",
                           subject_id="finding-1", decision="approve")
    with pytest.raises(AccessDenied):
        wf.transition(case.case_id, S.READY_TO_DRAFT, COORD, expected_version=version)
    assert wf.cases.get(case.case_id).status == S.WARRANTY_PENDING_OM.value
    assert len(rejected_events(wf, case.case_id)) == 2


def test_system_account_cannot_record_an_approval(wf, conn, case):
    force_status(conn, case.case_id, S.AWAITING_INVOICE_APPROVAL)
    with pytest.raises(AccessDenied):
        wf.record_approval(case.case_id, C8, subject_type="invoice",
                           subject_id="inv-1", decision="approve")


@pytest.mark.parametrize("decision", ["approve", "deny"])
def test_T09_operations_manager_decides_warranty(wf, conn, case, decision):
    version = force_status(conn, case.case_id, S.WARRANTY_PENDING_OM)
    approval = wf.record_approval(case.case_id, OM, subject_type="warranty",
                                  subject_id="finding-1", decision=decision)
    after = wf.transition(case.case_id, S.READY_TO_DRAFT, OM,
                          expected_version=version, approval_id=approval)
    assert after.status == S.READY_TO_DRAFT.value


def test_operations_manager_needs_approval_record_for_warranty(wf, conn, case):
    version = force_status(conn, case.case_id, S.WARRANTY_PENDING_OM)
    with pytest.raises(ApprovalRequired):
        wf.transition(case.case_id, S.READY_TO_DRAFT, OM, expected_version=version)


def test_approval_cannot_be_recorded_in_the_wrong_status(wf, conn, case):
    force_status(conn, case.case_id, S.AI_DRAFTED)
    with pytest.raises(InvalidTransition):
        wf.record_approval(case.case_id, OM, subject_type="warranty",
                           subject_id="finding-1", decision="approve")


# ---- Phase 0 exit criterion: invoice release needs a valid approval ------------------

@pytest.fixture
def awaiting_invoice(wf, conn, case):
    version = force_status(conn, case.case_id, S.AWAITING_INVOICE_APPROVAL)
    return case.case_id, version


def test_release_without_approval_record_is_rejected(wf, awaiting_invoice):
    case_id, version = awaiting_invoice
    with pytest.raises(ApprovalRequired):
        wf.transition(case_id, S.APPROVED_FOR_RELEASE, COORD, expected_version=version)
    assert wf.cases.get(case_id).status == S.AWAITING_INVOICE_APPROVAL.value
    assert rejected_events(wf, case_id)[-1]["payload"]["attempted"] == (
        "AWAITING_INVOICE_APPROVAL->APPROVED_FOR_RELEASE"
    )


def test_release_with_made_up_approval_id_is_rejected(wf, awaiting_invoice):
    case_id, version = awaiting_invoice
    with pytest.raises(ApprovalRequired):
        wf.transition(case_id, S.APPROVED_FOR_RELEASE, COORD,
                      expected_version=version, approval_id="ap-forged")


def test_release_with_someone_elses_approval_is_rejected(wf, awaiting_invoice):
    case_id, version = awaiting_invoice
    approval = wf.record_approval(case_id, COORD, subject_type="invoice",
                                  subject_id="inv-1", decision="approve")
    with pytest.raises(ApprovalRequired):
        wf.transition(case_id, S.APPROVED_FOR_RELEASE, COORD_2,
                      expected_version=version, approval_id=approval)


def test_release_with_a_deny_decision_is_rejected(wf, awaiting_invoice):
    case_id, version = awaiting_invoice
    approval = wf.record_approval(case_id, COORD, subject_type="invoice",
                                  subject_id="inv-1", decision="deny")
    with pytest.raises(ApprovalRequired):
        wf.transition(case_id, S.APPROVED_FOR_RELEASE, COORD,
                      expected_version=version, approval_id=approval)


def test_approval_from_another_case_is_rejected(wf, conn, awaiting_invoice):
    case_id, version = awaiting_invoice
    other = wf.create_case(TECH, work_order_no="WO-TEST-0002", client_site_id="site-synthetic-02")
    force_status(conn, other.case_id, S.AWAITING_INVOICE_APPROVAL)
    foreign = wf.record_approval(other.case_id, COORD, subject_type="invoice",
                                 subject_id="inv-2", decision="approve")
    with pytest.raises(ApprovalRequired):
        wf.transition(case_id, S.APPROVED_FOR_RELEASE, COORD,
                      expected_version=version, approval_id=foreign)


def test_approval_can_only_be_used_once(wf, conn, awaiting_invoice):
    case_id, version = awaiting_invoice
    approval = wf.record_approval(case_id, COORD, subject_type="invoice",
                                  subject_id="inv-1", decision="approve")
    wf.transition(case_id, S.APPROVED_FOR_RELEASE, COORD,
                  expected_version=version, approval_id=approval)
    # Put the case back in front of the gate and try to reuse the same approval.
    version = force_status(conn, case_id, S.AWAITING_INVOICE_APPROVAL)
    with pytest.raises(ApprovalRequired, match="already been used"):
        wf.transition(case_id, S.APPROVED_FOR_RELEASE, COORD,
                      expected_version=version, approval_id=approval)


# ---- concurrency and audit failure ---------------------------------------------------

def test_stale_version_is_rejected_and_nothing_changes(wf, conn, case):
    version = force_status(conn, case.case_id, S.AWAITING_COORDINATOR_REVIEW)
    with pytest.raises(StaleVersion):
        wf.transition(case.case_id, S.COORDINATOR_REVIEWED, COORD, expected_version=version - 1)
    assert wf.cases.get(case.case_id).version == version
    assert all(e["type"] != "transition" for e in wf.audit.events_for_case(case.case_id))


def test_T20_audit_write_failure_aborts_the_transition(wf, conn, case, monkeypatch):
    before = wf.cases.get(case.case_id)
    events_before = conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]

    def failing_append(self, **kwargs):
        raise AuditWriteError("simulated audit storage failure")

    monkeypatch.setattr(AuditLog, "append", failing_append)
    with pytest.raises(AuditWriteError):
        wf.transition(case.case_id, S.EXTRACTING, C8, expected_version=before.version)
    monkeypatch.undo()

    after = wf.cases.get(case.case_id)
    assert (after.status, after.version) == (before.status, before.version)
    assert conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == events_before


def test_only_technicians_create_cases(wf):
    for actor in (COORD, OM, CLIENT, C8):
        with pytest.raises(AccessDenied):
            wf.create_case(actor, work_order_no="WO-X", client_site_id="site-x")
