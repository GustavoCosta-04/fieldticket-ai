"""Loads the synthetic reference sets into the database: S2 parts catalog and S3 warranty
registry (sample_data/reference/*.csv, registered in docs/DATA_SOURCES.md). Codes are stored
normalized so lookups are exact matches (PR-08)."""

from __future__ import annotations

import csv
import sqlite3
from decimal import Decimal
from pathlib import Path

from .config import PROJECT_ROOT
from .ticket_schema import normalize_code

REFERENCE_DIR = PROJECT_ROOT / "sample_data" / "reference"


def load_reference_data(conn: sqlite3.Connection, ref_dir: Path = REFERENCE_DIR) -> tuple[int, int]:
    """Replace S2 and S3 with the CSV contents. Returns (parts, warranty records)."""
    with open(ref_dir / "parts_catalog.csv", newline="", encoding="utf-8") as fh:
        parts = [
            (normalize_code(r["part_number"]), r["description"],
             int(Decimal(r["unit_price"]) * 100))
            for r in csv.DictReader(fh)
        ]
    with open(ref_dir / "warranty_registry.csv", newline="", encoding="utf-8") as fh:
        warranties = [
            (normalize_code(r["model"]), normalize_code(r["serial"]), r["make"], r["install_date"],
             r["warranty_start"], r["warranty_end"], r["coverage"])
            for r in csv.DictReader(fh)
        ]
    conn.execute("DELETE FROM parts_catalog")
    conn.execute("DELETE FROM warranty_registry")
    conn.executemany("INSERT INTO parts_catalog VALUES (?, ?, ?)", parts)
    conn.executemany("INSERT INTO warranty_registry VALUES (?, ?, ?, ?, ?, ?, ?)", warranties)
    return len(parts), len(warranties)
