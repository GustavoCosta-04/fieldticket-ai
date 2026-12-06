"""Runtime configuration from environment variables (see .env.example), and the defaults
for the business settings the Operations Manager can change in the app."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class AppConfig:
    db_path: str
    data_dir: Path
    extractor: str  # "simulated" or "claude"
    claude_model: str
    extraction_timeout_s: float


def load_config() -> AppConfig:
    return AppConfig(
        db_path=os.environ.get("FIELDTICKET_DB", str(PROJECT_ROOT / "var" / "fieldticket.db")),
        data_dir=Path(os.environ.get("FIELDTICKET_DATA_DIR", str(PROJECT_ROOT / "var" / "uploads"))),
        extractor=os.environ.get("FIELDTICKET_EXTRACTOR", "simulated").strip().lower(),
        claude_model=os.environ.get("FIELDTICKET_CLAUDE_MODEL", "claude-opus-5-5"),
        extraction_timeout_s=float(os.environ.get("FIELDTICKET_EXTRACTION_TIMEOUT_S", "60")),
    )


# Business settings. Stored in the settings table; only the Operations Manager may change
# them, and every change is audited (NFR-06). Money is in cents.
DEFAULT_SETTINGS: dict[str, str] = {
    "confidence_threshold": "80",          # NFR-06 / PR-02
    "labor_rate_cents": "12500",           # $125.00 per hour
    "tax_rate_pct": "7.0",                 # applied to parts only (assumption, see README)
    "exception_total_cents": "250000",     # invoices over $2,500 need OM review (PR-11)
    "exception_labor_hours": "8",          # more than 8 labor hours on one visit (PR-11)
    "exception_warranty_credit_cents": "50000",  # warranty credit over $500 (PR-11)
    "release_token_ttl_s": "600",          # C13 token lifetime
}

SETTING_LABELS: dict[str, str] = {
    "confidence_threshold": "Confidence threshold (%)",
    "labor_rate_cents": "Standard labor rate (cents per hour)",
    "tax_rate_pct": "Sales tax on parts (%)",
    "exception_total_cents": "Exception: invoice total above (cents)",
    "exception_labor_hours": "Exception: labor hours above",
    "exception_warranty_credit_cents": "Exception: warranty credit above (cents)",
    "release_token_ttl_s": "Release token lifetime (seconds)",
}
