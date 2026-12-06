# Extraction evaluation: simulated

Run on 2026-12-06 over the 20 synthetic tickets in `sample_data/tickets/`, confidence threshold 80%.

> **Pipeline check only.** The simulated extractor replays hand-designed outputs. These numbers show that scoring and flagging work. They are not an AI accuracy result.

| Measure | Count | Share of fields |
|---|---:|---:|
| Fields on the 19 tickets that were extracted | 303 | 100% |
| Read correctly | 301 | 99.3% |
| Wrong or unreadable, but flagged for review | 1 | 0.3% |
| **Wrong and NOT flagged (confident error)** | 1 | 0.3% |
| Missed (not returned) | 0 | 0.0% |
| Correct but flagged anyway | 14 | 4.6% |
| Fields returned that are not on the ticket | 0 | |
| Tickets where extraction failed (manual entry) | 1 of 20 | |

| Ticket | Scenario | Fields | Correct | Flagged errors | Confident errors | Notes |
|---|---|---:|---:|---:|---:|---|
| T01 | clean | 15 | 15 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T02 | warranty_in_window | 17 | 17 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T03 | serial_smudged | 15 | 14 | 1 | 0 | 0 missed, 0 invented, 0.0s |
| T04 | refrigerant_qty_blank | 16 | 16 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T05 | unknown_part | 17 | 17 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T06 | high_labor_hours | 13 | 13 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T07 | provider_timeout | - | - | - | - | failed: simulated provider timeout (recorded scenario) |
| T08 | no_signature | 19 | 19 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T09 | serial_not_in_registry | 13 | 13 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T10 | clean | 15 | 15 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T11 | misread_part_number | 19 | 18 | 0 | 1 | 0 missed, 0 invented, 0.0s |
| T12 | clean | 15 | 15 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T13 | warranty_in_window | 15 | 15 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T14 | clean | 17 | 17 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T15 | messy_handwriting | 13 | 13 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T16 | clean | 17 | 17 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T17 | refrigerant_qty_blank | 18 | 18 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T18 | clean | 13 | 13 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T19 | unknown_part | 17 | 17 | 0 | 0 | 0 missed, 0 invented, 0.0s |
| T20 | clean | 19 | 19 | 0 | 0 | 0 missed, 0 invented, 0.0s |
