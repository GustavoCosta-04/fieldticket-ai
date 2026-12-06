"""T-02 extraction evaluation on the 20 synthetic tickets.

Compares extractor output with the ground truth (Txx.truth.json) field by field and writes a
Markdown report to docs/evidence/extraction_eval_<extractor>.md.

What matters most is not raw accuracy but where the errors land:
  * flagged error    - wrong or unreadable, but flagged (low confidence/unreadable), so the
                       coordinator must look at it. Costs time, not money.
  * confident error  - wrong AND not flagged. Only the coordinator's own reading, or a later
                       check (parts catalog, warranty registry), can catch it.

Usage:
  python scripts/evaluate_extraction.py --extractor simulated   # pipeline check only
  python scripts/evaluate_extraction.py --extractor claude      # real model; needs
        ANTHROPIC_API_KEY (or `ant auth login`). Makes 20 API calls; costs money.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fieldticket.extraction import DocumentInput, ExtractionError, make_extractor  # noqa: E402
from fieldticket.ticket_schema import normalize_code  # noqa: E402

TICKETS = ROOT / "sample_data" / "tickets"
CODE_FIELDS = {"equipment_model", "equipment_serial"} | {f"part_{i}_number" for i in range(1, 5)}


def same(name: str, got: str | None, want: str) -> bool:
    if got is None:
        return False
    if name in CODE_FIELDS:
        return normalize_code(got) == normalize_code(want)
    try:
        return abs(float(got) - float(want)) < 1e-9
    except ValueError:
        return " ".join(got.lower().split()) == " ".join(want.lower().split())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--extractor", choices=["simulated", "claude"], default="simulated")
    ap.add_argument("--threshold", type=int, default=80)
    args = ap.parse_args()
    extractor = make_extractor(args.extractor)

    rows, totals = [], {"fields": 0, "correct": 0, "flagged_err": 0, "confident_err": 0,
                        "missed": 0, "invented": 0, "flagged_ok": 0}
    failures = []
    for truth_file in sorted(TICKETS.glob("T*.truth.json")):
        truth = json.loads(truth_file.read_text(encoding="utf-8"))
        tid = truth["ticket"]
        docs = [DocumentInput("ticket-doc", "ticket", TICKETS / f"{tid}.png", "image/png")]
        plate = TICKETS / f"{tid}_nameplate.png"
        if plate.exists():
            docs.append(DocumentInput("nameplate-doc", "nameplate", plate, "image/png"))
        start = time.perf_counter()
        try:
            result = extractor.extract(docs)
        except ExtractionError as exc:
            failures.append((tid, str(exc)))
            rows.append((tid, truth["scenario"], "-", "-", "-", "-", f"failed: {exc}"))
            continue
        secs = time.perf_counter() - start
        got = {f.field_name: f for f in result.fields}
        t = {"fields": 0, "correct": 0, "flagged_err": 0, "confident_err": 0, "missed": 0,
             "invented": 0, "flagged_ok": 0}
        for name, want in truth["fields"].items():
            t["fields"] += 1
            f = got.get(name)
            if f is None:
                t["missed"] += 1
                continue
            flagged = f.unreadable or f.confidence < args.threshold
            if same(name, f.value, want):
                t["correct"] += 1
                t["flagged_ok"] += flagged
            elif flagged:
                t["flagged_err"] += 1
            else:
                t["confident_err"] += 1
        t["invented"] = sum(1 for n in got if n not in truth["fields"])
        for k in totals:
            totals[k] += t[k]
        rows.append((tid, truth["scenario"], t["fields"], t["correct"], t["flagged_err"],
                     t["confident_err"], f"{t['missed']} missed, {t['invented']} invented, {secs:.1f}s"))

    n = totals["fields"] or 1
    out = ROOT / "docs" / "evidence" / f"extraction_eval_{args.extractor}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# Extraction evaluation: {args.extractor}",
        "",
        f"Run on {date.today().isoformat()} over the 20 synthetic tickets in `sample_data/tickets/`, "
        f"confidence threshold {args.threshold}%.",
        "",
    ]
    if args.extractor == "simulated":
        lines += ["> **Pipeline check only.** The simulated extractor replays hand-designed outputs. "
                  "These numbers show that scoring and flagging work. They are not an AI accuracy result.", ""]
    lines += [
        "| Measure | Count | Share of fields |",
        "|---|---:|---:|",
        f"| Fields on the {20 - len(failures)} tickets that were extracted | {totals['fields']} | 100% |",
        f"| Read correctly | {totals['correct']} | {100 * totals['correct'] / n:.1f}% |",
        f"| Wrong or unreadable, but flagged for review | {totals['flagged_err']} | {100 * totals['flagged_err'] / n:.1f}% |",
        f"| **Wrong and NOT flagged (confident error)** | {totals['confident_err']} | {100 * totals['confident_err'] / n:.1f}% |",
        f"| Missed (not returned) | {totals['missed']} | {100 * totals['missed'] / n:.1f}% |",
        f"| Correct but flagged anyway | {totals['flagged_ok']} | {100 * totals['flagged_ok'] / n:.1f}% |",
        f"| Fields returned that are not on the ticket | {totals['invented']} | |",
        f"| Tickets where extraction failed (manual entry) | {len(failures)} of 20 | |",
        "",
        "| Ticket | Scenario | Fields | Correct | Flagged errors | Confident errors | Notes |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    lines += [f"| {' | '.join(str(c) for c in r)} |" for r in rows]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:22]))
    print(f"\nwritten to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
