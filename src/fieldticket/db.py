"""SQLite storage for the case store (C7), approval records, and audit log (C14).

The audit table is protected by triggers that reject UPDATE and DELETE, so the application
cannot change history. Someone with direct file access could still drop the triggers; the
hash chain in audit.py is what detects that kind of tampering (NFR-16).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id         TEXT PRIMARY KEY,
    work_order_no   TEXT NOT NULL,
    client_site_id  TEXT NOT NULL,
    technician_id   TEXT NOT NULL,
    status          TEXT NOT NULL,
    version         INTEGER NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id   TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES cases(case_id),
    subject_type  TEXT NOT NULL CHECK (subject_type IN ('warranty', 'invoice')),
    subject_id    TEXT NOT NULL,
    actor_id      TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    decision      TEXT NOT NULL CHECK (decision IN ('approve', 'deny')),
    timestamp     TEXT NOT NULL,
    consumed      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS audit_events (
    seq           INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      TEXT NOT NULL UNIQUE,
    case_id       TEXT,
    type          TEXT NOT NULL,
    actor_id      TEXT NOT NULL,
    actor_role    TEXT NOT NULL,
    payload       TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    prev_hash     TEXT NOT NULL,
    hash          TEXT NOT NULL,
    timestamp     TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;

CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;

-- C2 Document Store: registered files are never changed (hash recorded at registration).
CREATE TABLE IF NOT EXISTS documents (
    doc_id        TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES cases(case_id),
    type          TEXT NOT NULL CHECK (type IN ('ticket', 'nameplate', 'other')),
    uri           TEXT NOT NULL,
    sha256        TEXT NOT NULL,
    mime_type     TEXT NOT NULL,
    submitted_by  TEXT NOT NULL,
    submitted_at  TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS documents_no_update BEFORE UPDATE ON documents
BEGIN SELECT RAISE(ABORT, 'documents are immutable once registered'); END;

-- C4 Fact Store: ai_value/ai_confidence never change; value/state change only through
-- a ReviewAction (PR-14).
CREATE TABLE IF NOT EXISTS candidate_fields (
    field_id           TEXT PRIMARY KEY,
    case_id            TEXT NOT NULL REFERENCES cases(case_id),
    field_name         TEXT NOT NULL,
    ai_value           TEXT,
    ai_confidence      INTEGER NOT NULL CHECK (ai_confidence BETWEEN 0 AND 100),
    source_doc_id      TEXT,
    region             TEXT,
    value              TEXT,
    state              TEXT NOT NULL
        CHECK (state IN ('candidate', 'unreadable', 'validated', 'rejected')),
    origin             TEXT NOT NULL CHECK (origin IN ('ai', 'manual')),
    extractor_version  TEXT NOT NULL,
    prompt_version     TEXT NOT NULL,
    UNIQUE (case_id, field_name)
);

CREATE TABLE IF NOT EXISTS review_actions (
    action_id   TEXT PRIMARY KEY,
    case_id     TEXT NOT NULL REFERENCES cases(case_id),
    target_id   TEXT NOT NULL,
    action      TEXT NOT NULL,
    old_value   TEXT,
    new_value   TEXT,
    actor_id    TEXT NOT NULL,
    actor_role  TEXT NOT NULL,
    reason      TEXT,
    timestamp   TEXT NOT NULL
);

-- C5 Reconciliation findings. A re-run (after a dispute) supersedes earlier findings.
CREATE TABLE IF NOT EXISTS findings (
    finding_id        TEXT PRIMARY KEY,
    case_id           TEXT NOT NULL REFERENCES cases(case_id),
    run_no            INTEGER NOT NULL,
    kind              TEXT NOT NULL CHECK (kind IN
        ('part_match', 'part_unmatched', 'warranty_candidate', 'warranty_expired',
         'warranty_needs_data')),
    field_refs        TEXT NOT NULL,
    reference_ref     TEXT,
    reason_code       TEXT NOT NULL,
    details           TEXT NOT NULL,
    state             TEXT NOT NULL CHECK (state IN ('open', 'dispositioned', 'superseded')),
    disposition       TEXT,
    disposition_note  TEXT,
    unit_price_cents  INTEGER,
    qty               REAL
);

-- C6 Invoice Composer output. All money is integer cents.
CREATE TABLE IF NOT EXISTS invoices (
    invoice_id              TEXT PRIMARY KEY,
    case_id                 TEXT NOT NULL REFERENCES cases(case_id),
    state                   TEXT NOT NULL CHECK (state IN ('draft', 'superseded', 'sent')),
    labor_cents             INTEGER NOT NULL,
    parts_cents             INTEGER NOT NULL,
    tax_cents               INTEGER NOT NULL,
    warranty_credit_cents   INTEGER NOT NULL,
    warranty_credit_ref     TEXT,
    total_cents             INTEGER NOT NULL,
    exception_flags         TEXT NOT NULL,
    created_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    line_id           TEXT PRIMARY KEY,
    invoice_id        TEXT NOT NULL REFERENCES invoices(invoice_id),
    line_no           INTEGER NOT NULL,
    type              TEXT NOT NULL CHECK (type IN ('labor', 'part', 'warranty_credit')),
    description       TEXT NOT NULL,
    qty               REAL NOT NULL,
    unit_price_cents  INTEGER NOT NULL,
    amount_cents      INTEGER NOT NULL,
    origin_ref        TEXT NOT NULL
);

-- Operations Manager configuration (thresholds, rates); every change is audited.
CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

-- C13 release tokens and the mock ERP.
CREATE TABLE IF NOT EXISTS release_tokens (
    token        TEXT PRIMARY KEY,
    invoice_id   TEXT NOT NULL,
    approval_id  TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    used         INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS erp_postings (
    invoice_id  TEXT PRIMARY KEY,
    case_id     TEXT NOT NULL,
    posted_at   TEXT NOT NULL,
    payload     TEXT NOT NULL
);

-- Reference sets (synthetic): S2 parts catalog and S3 warranty registry.
CREATE TABLE IF NOT EXISTS parts_catalog (
    part_number       TEXT PRIMARY KEY,
    description       TEXT NOT NULL,
    unit_price_cents  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS warranty_registry (
    model           TEXT NOT NULL,
    serial          TEXT NOT NULL,
    make            TEXT NOT NULL,
    install_date    TEXT NOT NULL,
    warranty_start  TEXT NOT NULL,
    warranty_end    TEXT NOT NULL,
    coverage        TEXT NOT NULL,
    PRIMARY KEY (model, serial)
);
"""


def connect(path: str = ":memory:") -> sqlite3.Connection:
    """Open a database and create the schema if needed.

    isolation_level=None turns off the sqlite3 module's implicit transactions, so the only
    transactions are the explicit ones opened by transaction() below.
    """
    # check_same_thread=False: the web app shares one connection across its worker threads;
    # app.py serializes access with a lock.
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """All-or-nothing unit of work: commit if the block succeeds, roll back if it raises."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
