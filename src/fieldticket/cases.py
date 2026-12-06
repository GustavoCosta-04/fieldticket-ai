"""C7 Case Record + State Store: one authoritative status and version per work-order case.

Only the workflow (C8) calls set_status(). The version column gives optimistic concurrency:
an update made against an old version fails instead of silently overwriting (Section 7.7,
"stale edit").
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from .errors import CaseNotFound, StaleVersion


@dataclass(frozen=True)
class WorkOrderCase:
    case_id: str
    work_order_no: str
    client_site_id: str
    technician_id: str
    status: str
    version: int
    created_at: str
    updated_at: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CaseStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def insert(
        self, *, work_order_no: str, client_site_id: str, technician_id: str, status: str
    ) -> WorkOrderCase:
        now = _now()
        case = WorkOrderCase(
            case_id=f"wo-{uuid.uuid4().hex[:10]}",
            work_order_no=work_order_no,
            client_site_id=client_site_id,
            technician_id=technician_id,
            status=status,
            version=1,
            created_at=now,
            updated_at=now,
        )
        self.conn.execute(
            """INSERT INTO cases (case_id, work_order_no, client_site_id, technician_id,
                                  status, version, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                case.case_id,
                case.work_order_no,
                case.client_site_id,
                case.technician_id,
                case.status,
                case.version,
                case.created_at,
                case.updated_at,
            ),
        )
        return case

    def get(self, case_id: str) -> WorkOrderCase:
        row = self.conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
        if row is None:
            raise CaseNotFound(case_id)
        return WorkOrderCase(**dict(row))

    def set_status(self, case_id: str, new_status: str, expected_version: int) -> int:
        """Change status only if the case is still at expected_version. Returns the new version."""
        cur = self.conn.execute(
            """UPDATE cases SET status = ?, version = version + 1, updated_at = ?
               WHERE case_id = ? AND version = ?""",
            (new_status, _now(), case_id, expected_version),
        )
        if cur.rowcount != 1:
            raise StaleVersion(f"{case_id} is no longer at version {expected_version}")
        return expected_version + 1
