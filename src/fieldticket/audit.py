"""C14 Outcome + Audit Record: an append-only, hash-chained event log (NFR-16, FR-13).

Each event stores the hash of the event before it. Changing, removing, or reordering any
earlier event breaks the chain, and verify() reports where.

Known limit: deleting the newest event(s) leaves a shorter chain that still verifies.
Detecting that needs the head hash to be anchored somewhere outside the database
(for example, printed in each exported audit report). Planned for the audit export in Phase 8.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from .errors import AuditWriteError
from .identity import Actor

GENESIS_HASH = "0" * 64


def _canonical(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _event_hash(row: dict[str, Any]) -> str:
    body = {
        "event_id": row["event_id"],
        "case_id": row["case_id"],
        "type": row["type"],
        "actor_id": row["actor_id"],
        "actor_role": row["actor_role"],
        "payload_hash": row["payload_hash"],
        "prev_hash": row["prev_hash"],
        "timestamp": row["timestamp"],
    }
    return _sha256(_canonical(body))


class AuditLog:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def append(
        self,
        *,
        case_id: str | None,
        event_type: str,
        actor: Actor,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Append one event. The caller owns the transaction, so the event and the change it
        describes are committed together or not at all (PR-17)."""
        try:
            last = self.conn.execute(
                "SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            payload_json = _canonical(payload)
            row = {
                "event_id": f"ev-{uuid.uuid4().hex[:12]}",
                "case_id": case_id,
                "type": event_type,
                "actor_id": actor.actor_id,
                "actor_role": actor.role.value,
                "payload": payload_json,
                "payload_hash": _sha256(payload_json),
                "prev_hash": last["hash"] if last else GENESIS_HASH,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
            row["hash"] = _event_hash(row)
            self.conn.execute(
                """INSERT INTO audit_events
                   (event_id, case_id, type, actor_id, actor_role, payload,
                    payload_hash, prev_hash, hash, timestamp)
                   VALUES (:event_id, :case_id, :type, :actor_id, :actor_role, :payload,
                           :payload_hash, :prev_hash, :hash, :timestamp)""",
                row,
            )
        except sqlite3.Error as exc:
            raise AuditWriteError(str(exc)) from exc
        return row

    def verify(self) -> list[str]:
        """Recompute the whole chain. Returns a list of problems; an empty list means intact."""
        problems: list[str] = []
        expected_prev = GENESIS_HASH
        for r in self.conn.execute("SELECT * FROM audit_events ORDER BY seq"):
            row = dict(r)
            label = f"event seq={row['seq']} ({row['event_id']})"
            if _sha256(row["payload"]) != row["payload_hash"]:
                problems.append(f"{label}: payload does not match its payload_hash")
            if row["prev_hash"] != expected_prev:
                problems.append(f"{label}: prev_hash does not link to the previous event")
            if _event_hash(row) != row["hash"]:
                problems.append(f"{label}: stored hash does not match event contents")
            expected_prev = row["hash"]
        return problems

    def events_for_case(self, case_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM audit_events WHERE case_id = ? ORDER BY seq", (case_id,)
        )
        events = []
        for r in rows:
            event = dict(r)
            event["payload"] = json.loads(event["payload"])
            events.append(event)
        return events
