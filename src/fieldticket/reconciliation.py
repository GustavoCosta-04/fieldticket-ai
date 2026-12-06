"""C5 Reconciliation Service: checks validated parts against the parts catalog (S2) and the
equipment against the warranty registry (S3). It produces findings only; the Coordinator
dispositions part findings and only the Operations Manager decides warranty candidates.

  PR-06  reads validated facts only (the caller passes FactStore.validated_facts())
  PR-07  a part not in S2, or with no quantity, is part_unmatched with a reason code and
         reaches the invoice only after a Coordinator disposition
  PR-08  a warranty candidate needs an exact match on normalized model AND serial plus a
         service date inside the S3 window; anything less is needs_data, never a match
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date

from .ticket_schema import MAX_PARTS, normalize_code, parse_number

INFO_ONLY = "info_only"


@dataclass(frozen=True)
class Finding:
    finding_id: str
    case_id: str
    run_no: int
    kind: str
    field_refs: list[str]
    reference_ref: str | None
    reason_code: str
    details: dict
    state: str
    disposition: str | None
    disposition_note: str | None
    unit_price_cents: int | None
    qty: float | None

    @property
    def needs_coordinator(self) -> bool:
        return self.state == "open" and self.kind in ("part_match", "part_unmatched", "warranty_needs_data")


def _row(r: sqlite3.Row) -> Finding:
    d = dict(r)
    d["field_refs"] = json.loads(d["field_refs"])
    d["details"] = json.loads(d["details"])
    return Finding(**d)


def _parse_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


class Reconciler:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def run(self, case_id: str, facts: dict[str, str], field_ids: dict[str, str]) -> int:
        """Replace earlier findings with a fresh run. Call inside the caller's transaction."""
        run_no = (self.conn.execute(
            "SELECT COALESCE(MAX(run_no), 0) FROM findings WHERE case_id = ?", (case_id,)
        ).fetchone()[0]) + 1
        self.conn.execute(
            "UPDATE findings SET state = 'superseded' WHERE case_id = ? AND state != 'superseded'",
            (case_id,),
        )
        for i in range(1, MAX_PARTS + 1):
            self._part(case_id, run_no, i, facts, field_ids)
        self._warranty(case_id, run_no, facts, field_ids)
        return run_no

    def _add(self, case_id, run_no, kind, refs, reference_ref, reason, details,
             state="open", disposition=None, unit_price=None, qty=None) -> None:
        self.conn.execute(
            """INSERT INTO findings (finding_id, case_id, run_no, kind, field_refs, reference_ref,
                                     reason_code, details, state, disposition, unit_price_cents, qty)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (f"fd-{uuid.uuid4().hex[:10]}", case_id, run_no, kind, json.dumps(refs), reference_ref,
             reason, json.dumps(details), state, disposition, unit_price, qty),
        )

    def _part(self, case_id, run_no, i, facts, field_ids) -> None:
        number = facts.get(f"part_{i}_number")
        if not number:
            return
        refs = [field_ids[k] for k in (f"part_{i}_number", f"part_{i}_qty") if k in field_ids]
        qty = parse_number(facts.get(f"part_{i}_qty"))
        row = self.conn.execute(
            "SELECT * FROM parts_catalog WHERE part_number = ?", (normalize_code(number),)
        ).fetchone()
        details = {"line": i, "part_number": number, "qty": qty}
        if row is None:
            self._add(case_id, run_no, "part_unmatched", refs, None, "PART_NOT_IN_CATALOG", details, qty=qty)
            return
        details.update(description=row["description"], catalog_price_cents=row["unit_price_cents"])
        ref = f"S2:{row['part_number']}"
        if qty is None or qty <= 0:
            self._add(case_id, run_no, "part_unmatched", refs, ref, "QTY_MISSING", details,
                      unit_price=row["unit_price_cents"])
        else:
            self._add(case_id, run_no, "part_match", refs, ref, "MATCHED", details,
                      unit_price=row["unit_price_cents"], qty=qty)

    def _warranty(self, case_id, run_no, facts, field_ids) -> None:
        names = ("equipment_model", "equipment_serial", "service_date")
        refs = [field_ids[k] for k in names if k in field_ids]
        model, serial = normalize_code(facts.get("equipment_model")), normalize_code(facts.get("equipment_serial"))
        details = {"model": facts.get("equipment_model"), "serial": facts.get("equipment_serial"),
                   "service_date": facts.get("service_date")}
        if not model or not serial:
            self._add(case_id, run_no, "warranty_needs_data", refs, None,
                      "MODEL_OR_SERIAL_MISSING", details)
            return
        row = self.conn.execute(
            "SELECT * FROM warranty_registry WHERE model = ? AND serial = ?", (model, serial)
        ).fetchone()
        if row is None:
            self._add(case_id, run_no, "warranty_needs_data", refs, None, "NOT_IN_REGISTRY", details)
            return
        service = _parse_date(facts.get("service_date"))
        if service is None:
            self._add(case_id, run_no, "warranty_needs_data", refs, None, "SERVICE_DATE_INVALID", details)
            return
        ref = f"S3:{row['model']}/{row['serial']}"
        details.update(make=row["make"], warranty_start=row["warranty_start"],
                       warranty_end=row["warranty_end"], coverage=row["coverage"])
        start, end = date.fromisoformat(row["warranty_start"]), date.fromisoformat(row["warranty_end"])
        if start <= service <= end:
            self._add(case_id, run_no, "warranty_candidate", refs, ref, "IN_WINDOW", details)
        else:
            # Section 7.7: reported as expired, no credit, no claim task.
            self._add(case_id, run_no, "warranty_expired", refs, ref, "OUTSIDE_WINDOW", details,
                      state="dispositioned", disposition=INFO_ONLY)

    def current(self, case_id: str) -> list[Finding]:
        rows = self.conn.execute(
            "SELECT * FROM findings WHERE case_id = ? AND state != 'superseded' ORDER BY rowid",
            (case_id,),
        ).fetchall()
        return [_row(r) for r in rows]

    def get(self, finding_id: str) -> Finding | None:
        r = self.conn.execute("SELECT * FROM findings WHERE finding_id = ?", (finding_id,)).fetchone()
        return _row(r) if r else None

    def set_disposition(self, finding_id: str, disposition: str, note: str,
                        unit_price_cents: int | None, qty: float | None) -> None:
        self.conn.execute(
            """UPDATE findings SET state = 'dispositioned', disposition = ?, disposition_note = ?,
                                   unit_price_cents = ?, qty = ?
               WHERE finding_id = ?""",
            (disposition, note, unit_price_cents, qty, finding_id),
        )
