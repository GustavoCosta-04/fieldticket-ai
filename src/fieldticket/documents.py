"""C2 Document Store: registers submitted images with a SHA-256 hash. Files are written once
and the database row cannot be updated (trigger in db.py)."""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .extraction import DocumentInput

ALLOWED_MIME = {"image/png": ".png", "image/jpeg": ".jpg"}
MAX_BYTES = 5 * 1024 * 1024  # I-1: reject larger uploads with 413


class DocumentRejected(Exception):
    """400/413: wrong type or too large."""


@dataclass(frozen=True)
class StoredDocument:
    doc_id: str
    case_id: str
    type: str
    uri: str
    sha256: str
    mime_type: str


def sniff_mime(data: bytes) -> str | None:
    """Check the file's real type from its first bytes instead of trusting the upload header."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def check_upload(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise DocumentRejected("file is larger than 5 MB")
    mime = sniff_mime(data)
    if mime is None:
        raise DocumentRejected("only PNG or JPEG images are accepted")
    return mime


class DocumentStore:
    def __init__(self, conn: sqlite3.Connection, data_dir: Path) -> None:
        self.conn = conn
        self.data_dir = data_dir

    def register(self, case_id: str, doc_type: str, data: bytes, submitted_by: str) -> StoredDocument:
        """Write the file and its row. Call inside the caller's transaction."""
        mime = check_upload(data)
        doc_id = f"doc-{uuid.uuid4().hex[:10]}"
        sha = hashlib.sha256(data).hexdigest()
        rel = Path(case_id) / f"{doc_id}{ALLOWED_MIME[mime]}"
        target = self.data_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as fh:  # "x": never overwrite an existing file
            fh.write(data)
        self.conn.execute(
            """INSERT INTO documents (doc_id, case_id, type, uri, sha256, mime_type,
                                      submitted_by, submitted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (doc_id, case_id, doc_type, rel.as_posix(), sha, mime, submitted_by,
             datetime.now(timezone.utc).isoformat()),
        )
        return StoredDocument(doc_id, case_id, doc_type, rel.as_posix(), sha, mime)

    def for_case(self, case_id: str) -> list[StoredDocument]:
        rows = self.conn.execute(
            "SELECT doc_id, case_id, type, uri, sha256, mime_type FROM documents "
            "WHERE case_id = ? ORDER BY submitted_at", (case_id,)
        ).fetchall()
        return [StoredDocument(**dict(r)) for r in rows]

    def get(self, doc_id: str) -> StoredDocument | None:
        row = self.conn.execute(
            "SELECT doc_id, case_id, type, uri, sha256, mime_type FROM documents WHERE doc_id = ?",
            (doc_id,),
        ).fetchone()
        return StoredDocument(**dict(row)) if row else None

    def path(self, doc: StoredDocument) -> Path:
        return self.data_dir / doc.uri

    def verify(self, doc: StoredDocument) -> bool:
        """True if the file on disk still matches the hash recorded at registration."""
        p = self.path(doc)
        return p.exists() and hashlib.sha256(p.read_bytes()).hexdigest() == doc.sha256

    def as_inputs(self, case_id: str) -> list[DocumentInput]:
        return [DocumentInput(d.doc_id, d.type, self.path(d), d.mime_type) for d in self.for_case(case_id)]
