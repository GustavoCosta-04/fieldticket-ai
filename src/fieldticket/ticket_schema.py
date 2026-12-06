"""The structured service-ticket record that extraction produces and reviewers validate.

Field names are fixed here so the model output, the review screen, reconciliation, and the
invoice all agree. Parts are flattened into numbered fields (part_1_number, part_1_qty, ...)
so each one can be reviewed field by field like any other.
"""

from __future__ import annotations

import re

MAX_PARTS = 4

BASE_FIELDS: list[tuple[str, str]] = [
    ("client_name", "Client name"),
    ("site_address", "Site address"),
    ("service_date", "Service date (YYYY-MM-DD)"),
    ("technician_name", "Technician"),
    ("labor_hours", "Labor hours"),
    ("equipment_make", "Equipment make"),
    ("equipment_model", "Equipment model"),
    ("equipment_serial", "Equipment serial"),
    ("work_performed", "Work performed"),
    ("refrigerant_work", "Refrigerant work (yes/no)"),
    ("refrigerant_type", "Refrigerant type"),
    ("refrigerant_qty_lb", "Refrigerant added/recovered (lb)"),
    ("client_signature", "Client signature present (yes/no)"),
]

PART_FIELDS: list[tuple[str, str]] = []
for _i in range(1, MAX_PARTS + 1):
    PART_FIELDS.append((f"part_{_i}_number", f"Part {_i} number"))
    PART_FIELDS.append((f"part_{_i}_qty", f"Part {_i} quantity"))

ALL_FIELDS: list[tuple[str, str]] = BASE_FIELDS + PART_FIELDS
FIELD_NAMES: frozenset[str] = frozenset(name for name, _ in ALL_FIELDS)
LABELS: dict[str, str] = dict(ALL_FIELDS)

# A ticket cannot be marked COORDINATOR_REVIEWED while any of these is missing (PR-04).
# Refrigerant quantity is deliberately not here: when it is missing, the case is held in
# HELD_REFRIGERANT_DATA instead (PR-05), so the EPA hold is visible as its own status.
REQUIRED_FIELDS: tuple[str, ...] = (
    "client_name",
    "service_date",
    "labor_hours",
    "equipment_model",
    "equipment_serial",
    "refrigerant_work",
)


def normalize_code(value: str | None) -> str:
    """Normalize a model, serial, or part number for exact matching (PR-08).

    Uppercase and drop spaces, dashes, dots, and slashes. Letter/digit look-alikes (O/0, I/1)
    are NOT merged: guessing would turn an unreadable character into a false match.
    """
    if not value:
        return ""
    return re.sub(r"[\s\-./]", "", value).upper()


def is_yes(value: str | None) -> bool:
    return (value or "").strip().lower() in {"yes", "y", "true", "1", "x"}


def parse_number(value: str | None) -> float | None:
    if value is None:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
    return float(match.group()) if match else None
