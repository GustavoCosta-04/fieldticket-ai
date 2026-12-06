"""C4 Fact Store: candidate fields from extraction, the review actions on them, and the
validated facts that reconciliation and invoicing are allowed to read.

Rules enforced here:
  PR-02  a field below the confidence threshold (or unreadable) needs its own human action
  PR-06  validated_facts() returns only validated fields; candidates are never served
  PR-14  a correction never overwrites history; ai_value is kept and every change is a
         ReviewAction with actor, old value, new value, and reason
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from .errors import AccessDenied, FieldTicketError
from .extraction import ExtractionResult
from .identity import Actor
from .ticket_schema import FIELD_NAMES, REQUIRED_FIELDS

REVIEW_ACTIONS = ("accept", "correct", "reject")


class ReviewError(FieldTicketError):
    """422: the review action is not valid for this field."""


@dataclass(frozen=True)
class Field:
    field_id: str
    case_id: str
    field_name: str
    ai_value: str | None
    ai_confidence: int
    source_doc_id: str | None
    region: tuple[float, float, float, float] | None
    value: str | None
    state: str
    origin: str
    extractor_version: str
    prompt_version: str

    def needs_attention(self, threshold: int) -> bool:
        """Flagged for mandatory human review (NFR-06)."""
        return self.state == "unreadable" or (self.state == "candidate" and self.ai_confidence < threshold)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_field(row: sqlite3.Row) -> Field:
    d = dict(row)
    d["region"] = tuple(json.loads(d["region"])) if d["region"] else None
    return Field(**d)


class FactStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def store_candidates(self, case_id: str, result: ExtractionResult) -> int:
        """Insert extraction output as candidates. Call inside the caller's transaction."""
        for f in result.fields:
            self.conn.execute(
                """INSERT INTO candidate_fields
                   (field_id, case_id, field_name, ai_value, ai_confidence, source_doc_id, region,
                    value, state, origin, extractor_version, prompt_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ai', ?, ?)""",
                (
                    f"f-{uuid.uuid4().hex[:10]}", case_id, f.field_name, f.value, f.confidence,
                    f.doc_id, json.dumps(list(f.region)), f.value,
                    "unreadable" if f.unreadable else "candidate",
                    result.extractor_version, result.prompt_version,
                ),
            )
        return len(result.fields)

    def fields(self, case_id: str) -> list[Field]:
        rows = self.conn.execute(
            "SELECT * FROM candidate_fields WHERE case_id = ? ORDER BY rowid", (case_id,)
        ).fetchall()
        return [_row_to_field(r) for r in rows]

    def field_by_name(self, case_id: str, name: str) -> Field | None:
        row = self.conn.execute(
            "SELECT * FROM candidate_fields WHERE case_id = ? AND field_name = ?", (case_id, name)
        ).fetchone()
        return _row_to_field(row) if row else None

    def review(
        self,
        case_id: str,
        actor: Actor,
        field_name: str,
        action: str,
        *,
        new_value: str | None = None,
        reason: str = "",
    ) -> str:
        """Apply one human review action. Call inside the caller's transaction.

        If the field was never extracted (missing from the model output, or the case is in
        manual entry), "correct" creates it with origin='manual'.
        """
        if not actor.is_human:
            raise AccessDenied("only a person can review fields")
        if action not in REVIEW_ACTIONS:
            raise ReviewError(f"unknown action {action!r}")
        if field_name not in FIELD_NAMES:
            raise ReviewError(f"unknown field {field_name!r}")
        field = self.field_by_name(case_id, field_name)
        if action == "correct":
            if new_value is None or not new_value.strip():
                raise ReviewError("a correction needs a value")
            new_value = new_value.strip()
        if field is None:
            if action != "correct":
                raise ReviewError(f"{field_name} was not extracted; enter a value instead")
            field_id = f"f-{uuid.uuid4().hex[:10]}"
            self.conn.execute(
                """INSERT INTO candidate_fields
                   (field_id, case_id, field_name, ai_value, ai_confidence, source_doc_id, region,
                    value, state, origin, extractor_version, prompt_version)
                   VALUES (?, ?, ?, NULL, 0, NULL, NULL, ?, 'validated', 'manual', 'manual', 'n/a')""",
                (field_id, case_id, field_name, new_value),
            )
            old_value = None
        else:
            field_id = field.field_id
            old_value = field.value
            if action == "accept":
                if field.state == "unreadable" or not field.value:
                    raise ReviewError("an unreadable field cannot be accepted; enter the value or reject it")
                state, value = "validated", field.value
            elif action == "correct":
                state, value = "validated", new_value
            else:
                state, value = "rejected", None
            self.conn.execute(
                "UPDATE candidate_fields SET value = ?, state = ? WHERE field_id = ?",
                (value, state, field_id),
            )
        action_id = f"ra-{uuid.uuid4().hex[:10]}"
        self.conn.execute(
            """INSERT INTO review_actions (action_id, case_id, target_id, action, old_value,
                                           new_value, actor_id, actor_role, reason, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (action_id, case_id, field_id, action, old_value,
             new_value if action == "correct" else (old_value if action == "accept" else None),
             actor.actor_id, actor.role.value, reason, _now()),
        )
        return action_id

    def review_actions(self, case_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM review_actions WHERE case_id = ? ORDER BY timestamp", (case_id,))]

    def blocking_problems(self, case_id: str, threshold: int) -> list[str]:
        """Why the ticket cannot be marked reviewed yet (empty list = ready)."""
        problems = []
        by_name = {f.field_name: f for f in self.fields(case_id)}
        for f in by_name.values():
            if f.needs_attention(threshold):
                problems.append(f"{f.field_name} is flagged and needs a decision")
        unreviewed = sorted(f.field_name for f in by_name.values()
                            if f.state == "candidate" and not f.needs_attention(threshold))
        if unreviewed:
            problems.append(f"{len(unreviewed)} field(s) not reviewed yet: {', '.join(unreviewed)}")
        missing = [name for name in REQUIRED_FIELDS
                   if (by_name.get(name) is None or by_name[name].state != "validated"
                       or not by_name[name].value)
                   and not (by_name.get(name) and by_name[name].needs_attention(threshold))]
        if missing:
            problems.append(f"required field(s) without a validated value: {', '.join(missing)}")
        return problems

    def validated_facts(self, case_id: str) -> dict[str, str]:
        """PR-06: the only view reconciliation and invoicing get. Candidates never appear."""
        rows = self.conn.execute(
            "SELECT field_name, value FROM candidate_fields "
            "WHERE case_id = ? AND state = 'validated' AND value IS NOT NULL", (case_id,)
        ).fetchall()
        return {r["field_name"]: r["value"] for r in rows}

    def validated_field_ids(self, case_id: str) -> dict[str, str]:
        rows = self.conn.execute(
            "SELECT field_name, field_id FROM candidate_fields WHERE case_id = ? AND state = 'validated'",
            (case_id,),
        ).fetchall()
        return {r["field_name"]: r["field_id"] for r in rows}
