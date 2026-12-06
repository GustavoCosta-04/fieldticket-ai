"""T-21 (NFR-02): every role checked against every action.

The expected matrix is typed out here by hand from the stakeholder matrix (Assignment 1,
Section 2) instead of being read from identity.PERMISSIONS, so a wrong permission in the
code shows up as a test failure.
"""

import pytest

from fieldticket.errors import AccessDenied
from fieldticket.identity import HUMAN_ROLES, Action, Actor, Role, is_allowed, require

A = Action
EXPECTED_ALLOWED = {
    Role.TECHNICIAN: {A.SUBMIT_TICKET, A.REPLY_CLARIFICATION, A.CONFIRM_REFRIGERANT},
    Role.COORDINATOR: {
        A.REVIEW_TICKET,
        A.REQUEST_CLARIFICATION,
        A.CONFIRM_REFRIGERANT,
        A.DISPOSE_FINDINGS,
        A.APPROVE_INVOICE,
    },
    Role.OPERATIONS_MANAGER: {
        A.APPROVE_WARRANTY,
        A.APPROVE_EXCEPTION_INVOICE,
        A.APPROVE_INVOICE,
        A.CONFIGURE_THRESHOLD,
        A.EXPORT_AUDIT,
    },
    Role.CLIENT_AP_VIEWER: {A.VIEW_SENT_INVOICE, A.SUBMIT_DISPUTE},
    Role.SYSTEM: {A.RUN_SYSTEM_STEP},
}

MATRIX = [(role, action) for role in Role for action in Action]


@pytest.mark.parametrize("role,action", MATRIX, ids=[f"{r.value}:{a.value}" for r, a in MATRIX])
def test_role_action_matrix(role, action):
    actor = Actor(f"{role.value}-x", role)
    expected = action in EXPECTED_ALLOWED[role]
    assert is_allowed(actor, action) is expected
    if not expected:
        with pytest.raises(AccessDenied):
            require(actor, action)


def test_only_operations_manager_can_approve_warranty():
    allowed = {role for role in Role if is_allowed(Actor("x", role), A.APPROVE_WARRANTY)}
    assert allowed == {Role.OPERATIONS_MANAGER}


def test_system_accounts_hold_no_human_permission():
    system = Actor("C8", Role.SYSTEM)
    assert not system.is_human
    assert Role.SYSTEM not in HUMAN_ROLES
    human_actions = set(Action) - {A.RUN_SYSTEM_STEP}
    assert not any(is_allowed(system, a) for a in human_actions)


def test_no_human_role_can_run_system_steps():
    for role in HUMAN_ROLES:
        assert not is_allowed(Actor("x", role), A.RUN_SYSTEM_STEP)
