import pytest

from fieldticket.db import connect
from fieldticket.identity import Actor, Role
from fieldticket.workflow import Workflow

# Synthetic test accounts only (docs/DATA_SOURCES.md).
TECH = Actor("tech-01", Role.TECHNICIAN)
COORD = Actor("coord-01", Role.COORDINATOR)
COORD_2 = Actor("coord-02", Role.COORDINATOR)
OM = Actor("om-01", Role.OPERATIONS_MANAGER)
CLIENT = Actor("client-ap-01", Role.CLIENT_AP_VIEWER)
C8 = Actor("C8-orchestrator", Role.SYSTEM)

ALL_ACTORS = [TECH, COORD, OM, CLIENT, C8]


@pytest.fixture
def conn():
    c = connect(":memory:")
    yield c
    c.close()


@pytest.fixture
def wf(conn):
    return Workflow(conn)


@pytest.fixture
def case(wf):
    return wf.create_case(TECH, work_order_no="WO-TEST-0001", client_site_id="site-synthetic-01")


def force_status(conn, case_id, status):
    """Test setup only: put a case directly into a status without going through C8.
    Used to test the guard from every status without replaying a full path each time."""
    conn.execute(
        "UPDATE cases SET status = ?, version = version + 1 WHERE case_id = ?",
        (getattr(status, "value", status), case_id),
    )
    return conn.execute("SELECT version FROM cases WHERE case_id = ?", (case_id,)).fetchone()[0]
