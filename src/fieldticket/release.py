"""C13 ERP/Billing Adapter with release tokens, posting to a mock ERP table.

C8 issues a release token only after an invoice ApprovalRecord exists. The token is
single-use, short-lived, and bound to one invoice and one approval. C13 refuses to post
without a valid token (PR-13, NFR-11). Posting is idempotent on invoice_id (I-11).
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from .errors import FieldTicketError


class ReleaseRejected(FieldTicketError):
    """403: missing, expired, reused, or mismatched release token."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def issue_token(conn: sqlite3.Connection, invoice_id: str, approval_id: str, ttl_s: int) -> str:
    """Call inside a transaction, after checking that approval_id approves this invoice."""
    token = secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO release_tokens (token, invoice_id, approval_id, expires_at) VALUES (?, ?, ?, ?)",
        (token, invoice_id, approval_id, (_now() + timedelta(seconds=ttl_s)).isoformat()),
    )
    return token


def check_and_use_token(conn: sqlite3.Connection, token: str | None, invoice_id: str, approval_id: str) -> None:
    """Validate and burn the token. Call inside the posting transaction."""
    if not token:
        raise ReleaseRejected("no release token")
    row = conn.execute("SELECT * FROM release_tokens WHERE token = ?", (token,)).fetchone()
    if row is None:
        raise ReleaseRejected("unknown release token")
    if row["used"]:
        raise ReleaseRejected("release token was already used")
    if row["invoice_id"] != invoice_id or row["approval_id"] != approval_id:
        raise ReleaseRejected("release token does not match this invoice and approval")
    if datetime.fromisoformat(row["expires_at"]) < _now():
        raise ReleaseRejected("release token has expired")
    approval = conn.execute(
        "SELECT * FROM approvals WHERE approval_id = ? AND subject_type = 'invoice' "
        "AND subject_id = ? AND decision = 'approve'", (approval_id, invoice_id)
    ).fetchone()
    if approval is None:
        raise ReleaseRejected("no approval record for this invoice")
    conn.execute("UPDATE release_tokens SET used = 1 WHERE token = ?", (token,))


def post_to_mock_erp(conn: sqlite3.Connection, case_id: str, invoice: dict) -> bool:
    """Write the invoice to the mock ERP. Returns False if it was already posted (idempotent)."""
    exists = conn.execute("SELECT 1 FROM erp_postings WHERE invoice_id = ?", (invoice["invoice_id"],)).fetchone()
    if exists:
        return False
    conn.execute(
        "INSERT INTO erp_postings (invoice_id, case_id, posted_at, payload) VALUES (?, ?, ?, ?)",
        (invoice["invoice_id"], case_id, _now().isoformat(), json.dumps(invoice, default=str)),
    )
    conn.execute("UPDATE invoices SET state = 'sent' WHERE invoice_id = ?", (invoice["invoice_id"],))
    return True
