"""Phase 0 demonstration: run with  python -m fieldticket.demo

Walks one synthetic case through the control foundation and shows the three things Phase 0
must prove: a gate cannot be skipped, a wrong role cannot approve, and a tampered audit
entry is detected.
"""

from __future__ import annotations

from .db import connect
from .errors import FieldTicketError
from .identity import Actor, Role
from .workflow import Status, Workflow

TECH = Actor("tech-01", Role.TECHNICIAN)
COORD = Actor("coord-01", Role.COORDINATOR)
OM = Actor("om-01", Role.OPERATIONS_MANAGER)
C8 = Actor("C8-orchestrator", Role.SYSTEM)


def _say(ok: bool, text: str) -> None:
    print(f"  [{'OK' if ok else 'BLOCKED':<7}] {text}")


def _try(label: str, fn) -> None:
    try:
        fn()
        _say(True, label)
    except FieldTicketError as exc:
        _say(False, f"{label}\n             -> {type(exc).__name__}: {exc}")


def main() -> None:
    wf = Workflow(connect(":memory:"))
    case = wf.create_case(TECH, work_order_no="WO-DEMO-0001", client_site_id="site-synthetic-01")
    cid = case.case_id

    def go(to, actor, **kw):
        return wf.transition(cid, to, actor, expected_version=wf.cases.get(cid).version, **kw)

    print(f"\nCase {cid} created by {TECH.actor_id} (status SUBMITTED)\n")

    print("1. Trying to skip the gates")
    _try("C8 jumps SUBMITTED -> SENT_TO_CLIENT", lambda: go(Status.SENT_TO_CLIENT, C8))

    print("\n2. Normal path up to coordinator review")
    for to, actor in [
        (Status.EXTRACTING, C8),
        (Status.AI_DRAFTED, C8),
        (Status.AWAITING_COORDINATOR_REVIEW, C8),
    ]:
        _try(f"{actor.actor_id}: -> {to.value}", lambda to=to, actor=actor: go(to, actor))
    _try("Technician marks own ticket reviewed",
         lambda: go(Status.COORDINATOR_REVIEWED, TECH))
    _try("Coordinator marks ticket reviewed",
         lambda: go(Status.COORDINATOR_REVIEWED, COORD))
    for to in (Status.RECONCILING, Status.AWAITING_PARTS_DISPOSITION):
        _try(f"C8: -> {to.value}", lambda to=to: go(to, C8))
    _try("Coordinator routes warranty candidate to Ops Manager",
         lambda: go(Status.WARRANTY_PENDING_OM, COORD))

    print("\n3. Warranty decision")
    _try("Coordinator approves the warranty",
         lambda: wf.record_approval(cid, COORD, subject_type="warranty",
                                    subject_id="finding-1", decision="approve"))
    _try("Ops Manager moves on without an approval record",
         lambda: go(Status.READY_TO_DRAFT, OM))
    approval = wf.record_approval(cid, OM, subject_type="warranty",
                                  subject_id="finding-1", decision="approve")
    _say(True, f"Ops Manager records approval {approval}")
    _try("Ops Manager moves to READY_TO_DRAFT using the approval",
         lambda: go(Status.READY_TO_DRAFT, OM, approval_id=approval))

    print("\n4. Audit log")
    events = wf.audit.events_for_case(cid)
    rejected = sum(e["type"] == "action_rejected" for e in events)
    print(f"  {len(events)} events for this case, {rejected} of them rejected attempts")
    print(f"  Chain check before tampering: {wf.audit.verify() or 'intact'}")
    wf.conn.execute("DROP TRIGGER audit_no_update")  # simulate direct database access
    wf.conn.execute(
        "UPDATE audit_events SET actor_id = 'coord-01' WHERE type = 'approval_recorded'"
    )
    print("  Someone edits the approval event to say the Coordinator approved it...")
    for problem in wf.audit.verify():
        print(f"  DETECTED: {problem}")
    print()


if __name__ == "__main__":
    main()
