"""C6 Invoice Composer. Deterministic arithmetic only (PR-10): the model never computes a
price, tax, credit, or total. Every line carries an origin_ref back to the validated field,
catalog record, finding, or approval it came from (NFR-07).

Pricing assumptions (stated in the README and report; changeable in settings):
  * labor = validated labor hours x the standard labor rate
  * sales tax applies to parts only, after any warranty credit
  * an approved warranty credit covers the parts on this visit, not labor
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from .reconciliation import Finding
from .ticket_schema import is_yes, parse_number


@dataclass
class Line:
    type: str
    description: str
    qty: float
    unit_price_cents: int
    amount_cents: int
    origin_ref: str


@dataclass
class Draft:
    lines: list[Line] = field(default_factory=list)
    labor_cents: int = 0
    parts_cents: int = 0
    tax_cents: int = 0
    warranty_credit_cents: int = 0
    warranty_credit_ref: str | None = None
    total_cents: int = 0
    exception_flags: list[str] = field(default_factory=list)


def money(qty: float, unit_cents: int) -> int:
    """qty x unit price, rounded half-up to the cent."""
    return int((Decimal(str(qty)) * Decimal(unit_cents)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def percent(amount_cents: int, pct: float) -> int:
    return int((Decimal(amount_cents) * Decimal(str(pct)) / Decimal(100)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))


class InvoiceError(Exception):
    pass


def compose(
    facts: dict[str, str],
    field_ids: dict[str, str],
    findings: list[Finding],
    settings: dict[str, str],
    warranty_approval_id: str | None,
) -> Draft:
    """Build the invoice from validated facts, dispositioned findings, and (if any) an
    Operations-Manager-approved warranty decision."""
    d = Draft()
    hours = parse_number(facts.get("labor_hours"))
    if hours is None:
        raise InvoiceError("labor hours are not a number")
    rate = int(settings["labor_rate_cents"])
    d.labor_cents = money(hours, rate)
    d.lines.append(Line("labor", f"Labor, {hours:g} h at standard rate", hours, rate,
                        d.labor_cents, f"field:{field_ids.get('labor_hours')}"))

    for f in findings:
        if f.kind not in ("part_match", "part_unmatched") or f.disposition != "bill":
            continue
        if f.qty is None or f.unit_price_cents is None:
            raise InvoiceError(f"finding {f.finding_id} is billed without qty or price")
        amount = money(f.qty, f.unit_price_cents)
        desc = f.details.get("description") or "Part (price set by coordinator)"
        origin = f.reference_ref or f"finding:{f.finding_id} (manual price)"
        d.lines.append(Line("part", f"{f.details['part_number']} {desc}", f.qty, f.unit_price_cents,
                            amount, origin))
        d.parts_cents += amount

    warranty = next((f for f in findings if f.kind == "warranty_candidate"
                     and f.disposition == "approved"), None)
    if warranty is not None:
        if not warranty_approval_id:
            raise InvoiceError("approved warranty candidate has no ApprovalRecord")
        d.warranty_credit_cents = d.parts_cents
        d.warranty_credit_ref = warranty_approval_id
        if d.warranty_credit_cents:
            d.lines.append(Line("warranty_credit", f"Manufacturer warranty credit ({warranty.reference_ref})",
                                1, -d.warranty_credit_cents, -d.warranty_credit_cents,
                                f"approval:{warranty_approval_id}"))

    d.tax_cents = percent(d.parts_cents - d.warranty_credit_cents, float(settings["tax_rate_pct"]))
    d.total_cents = d.labor_cents + d.parts_cents - d.warranty_credit_cents + d.tax_cents

    # PR-11 exception rules.
    if d.total_cents > int(settings["exception_total_cents"]):
        d.exception_flags.append("TOTAL_ABOVE_THRESHOLD")
    if hours > float(settings["exception_labor_hours"]):
        d.exception_flags.append("LABOR_HOURS_ABOVE_THRESHOLD")
    if d.warranty_credit_cents > int(settings["exception_warranty_credit_cents"]):
        d.exception_flags.append("WARRANTY_CREDIT_ABOVE_THRESHOLD")
    if not is_yes(facts.get("client_signature")):
        d.exception_flags.append("NO_CLIENT_SIGNATURE")
    return d


def save(conn: sqlite3.Connection, case_id: str, draft: Draft) -> str:
    """Store a draft invoice, superseding any earlier draft. Call inside a transaction."""
    conn.execute("UPDATE invoices SET state = 'superseded' WHERE case_id = ? AND state = 'draft'", (case_id,))
    invoice_id = f"inv-{uuid.uuid4().hex[:10]}"
    conn.execute(
        """INSERT INTO invoices (invoice_id, case_id, state, labor_cents, parts_cents, tax_cents,
                                 warranty_credit_cents, warranty_credit_ref, total_cents,
                                 exception_flags, created_at)
           VALUES (?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?)""",
        (invoice_id, case_id, draft.labor_cents, draft.parts_cents, draft.tax_cents,
         draft.warranty_credit_cents, draft.warranty_credit_ref, draft.total_cents,
         json.dumps(draft.exception_flags), datetime.now(timezone.utc).isoformat()),
    )
    for n, line in enumerate(draft.lines, start=1):
        conn.execute(
            """INSERT INTO invoice_lines (line_id, invoice_id, line_no, type, description, qty,
                                          unit_price_cents, amount_cents, origin_ref)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (f"ln-{uuid.uuid4().hex[:8]}", invoice_id, n, line.type, line.description, line.qty,
             line.unit_price_cents, line.amount_cents, line.origin_ref),
        )
    return invoice_id


def latest(conn: sqlite3.Connection, case_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM invoices WHERE case_id = ? AND state != 'superseded' ORDER BY rowid DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if row is None:
        return None
    inv = dict(row)
    inv["exception_flags"] = json.loads(inv["exception_flags"])
    inv["lines"] = [dict(r) for r in conn.execute(
        "SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY line_no", (inv["invoice_id"],))]
    return inv
