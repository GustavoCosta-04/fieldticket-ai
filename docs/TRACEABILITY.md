# Traceability: requirements → components → tests

Requirement IDs are from the Solution Design Report (Assignments 1 and 2). Status:
**Done** = implemented and tested · **Partial** = implemented with a stated limit · **Not built** = out of the prototype's scope.

## Functional requirements

| ID | Requirement (short) | Components / code | Test evidence | Status |
|---|---|---|---|---|
| FR-01 | Technician submits ticket + photos | C1 `service.submit_ticket`, C2 `documents.py`, `submit.html` | `test_T01_*`, `test_I2_*`, `test_I1_*`, walkthrough | Done (web form, not a native mobile app) |
| FR-02 | AI turns ticket into structured draft with confidence / "unreadable" | C3 `extraction.py`, C4 `facts.py` | `test_T02_*`, `test_PR01_*`, `test_extraction_validation.py`, `scripts/evaluate_extraction.py` | Partial: real-model accuracy is measured only when the Claude evaluation is run |
| FR-03 | Coordinator reviews field by field; status changes only by a named action | C11 `case.html`, C4 `FactStore.review`, C8 | `test_T04_*`, `test_PR14_*`, `test_coordinator_marks_ticket_reviewed_*` | Done |
| FR-04 | Illegible or low-confidence → held, sent back to the technician | C8 edge rule, `request_clarification` / `reply_clarification` | `test_T05_*`, `test_cannot_mark_reviewed_with_flagged_fields_directly` | Done |
| FR-05 | Parts checked against the parts catalog; unmatched parts need a decision | C5 `reconciliation.py` | `test_T06_*`, `test_confident_misread_is_caught_by_the_catalog_check` | Done |
| FR-06 | Warranty status from model, serial, and date | C5 | `test_T07_warranty_status[...]` | Done |
| FR-07 | Warranty candidate → OM approval only | C8 gate + approval record, C12 | `test_T08_*`, `test_T09_*`, `test_PR09_*` | Done |
| FR-08 | Refrigerant type and quantity recorded; hold when missing | C8 edge rules, `confirm_refrigerant` | `test_T10_*`, walkthrough T04 | Done |
| FR-09 | Draft invoice from reviewed ticket | C6 `invoicing.py` | `test_T11_*` (hand-calculated control sum), `test_warranty_credit_only_after_om_approval` | Done |
| FR-10 | Exceptions flagged by configurable rules | C6, C8 `is_exception` rule | `test_T12_*`, `test_no_signature_is_an_exception` | Done (rules: total, hours, credit, signature) |
| FR-11 | Exception invoice needs OM review | C8 `exception_needs_om` | `test_T12_*`, `test_PR12_*` | Done (OM can approve, not edit the invoice) |
| FR-12 | Every invoice needs a human approval before transmission | C8 approval gate, C13 tokens | `test_T13_*`, `test_T14_*` (no, forged, reused, expired, mismatched token), T-15 gate tests | Done |
| FR-13 | Full audit trail per work order | C14 `audit.py`, `export_audit` | `test_T18_*`, `test_audit.py`, `test_T20_*` | Done |
| FR-14 | Client dispute reopens and goes through the same approval path | C1 `dispute`, C8 | `test_T17_*`, walkthrough | Done |

## Non-functional requirements

| ID | Requirement (short) | How it is addressed | Evidence | Status |
|---|---|---|---|---|
| NFR-01 | TLS, AES-256 at rest | Not in the prototype (local only) | – | Not built |
| NFR-02 | RBAC, 4 roles | C15 permission matrix checked on every action | `test_identity.py` (70 role×action pairs), `test_web.py` | Done (demo login, see limits) |
| NFR-03 | SOC 2 for hosting / AI provider | Document review, not code | – | Not testable in prototype |
| NFR-04 | Retention periods | – | – | Not built |
| NFR-05 | Every AI field links to its source | `source_doc_id` + `region`, shown as boxes on the image | `test_T02_*`, screenshot 02 | Done (retrieval timing not measured) |
| NFR-06 | Confidence + 80% threshold, OM-only and logged changes | `facts.needs_attention`, settings | `test_PR02_*`, `test_settings_only_by_om_and_audited` | Done |
| NFR-07 | Every invoice line traceable | `origin_ref` on every line | `test_T11_*` | Done |
| NFR-08 | Extraction under 30 s p95 | – | Measured only with the Claude evaluation | Not measured |
| NFR-09 | Draft invoice under 2 min | Drafting is synchronous and instant | – | Done (not formally timed) |
| NFR-10 | 99.5% uptime | – | – | Not testable in prototype |
| NFR-11 | Zero automated transmission paths | C8 approval gate + C13 token check | T-13, T-14, T-15, `test_rules_cannot_be_bypassed.py` | Done |
| NFR-12 | No code path auto-approves a warranty | Gate needs an OM ApprovalRecord made by the same person | T-08, T-09, `test_system_account_cannot_record_an_approval` | Done |
| NFR-13 | Refrigerant hold until a person confirms | C8 edge rules | `test_T10_*` | Done |
| NFR-14/15 | Usability timing | – | – | Not measured (no participants) |
| NFR-16 | Tamper-evident audit log | SHA-256 hash chain + append-only triggers | `test_audit.py` (T-19) | Done (newest-event deletion needs an external anchor) |
| NFR-17 | Audit export under 60 s | `/cases/{id}/audit.json` | `test_T18_*` | Done |
| NFR-18 | AI outage → manual entry | `EXTRACTION_FAILED` path | `test_NFR18_*`, walkthrough T07 | Done |
| NFR-19 | Synthetic data only; provider does not train on data | `docs/DATA_SOURCES.md` | – | Done for data; provider terms to be confirmed |

## Processing rules (Assignment 2 §7.6)

| Rule | Where enforced | Test |
|---|---|---|
| PR-01 unreadable is never guessed | `extraction.validate_batch`, prompt | `test_PR01_*`, validation tests |
| PR-02 low confidence needs its own action | `facts.needs_attention`, `accept_confident_fields` | `test_PR02_*` |
| PR-03 invalid batch rejected whole | `extraction.validate_batch` | `test_one_bad_field_rejects_the_whole_batch` |
| PR-04 unresolved required field blocks review | edge rule `review_complete` | `test_T04_*` |
| PR-05 refrigerant hold | edge rules `refrigerant_*` | `test_T10_*` |
| PR-06 C5/C6 read validated facts only | `FactStore.validated_facts` | `test_T16_*` |
| PR-07 unmatched part needs disposition | edge rule `ready_to_draft` | `test_T06_*` |
| PR-08 exact match for warranty | `normalize_code`, registry lookup | `test_T07_*` |
| PR-09 every candidate goes to the OM | edge rules `ready_to_draft`, `warranty_route` | `test_PR09_*` |
| PR-10 deterministic invoice arithmetic | `invoicing.compose` (Decimal, integer cents) | `test_T11_*` |
| PR-11 exception rules | `invoicing.compose`, edge rule `is_exception` | `test_T12_*` |
| PR-12 exception invoices need the OM | edge rule `exception_needs_om` | `test_PR12_*` |
| PR-13 C13 posts only with a valid token | `release.check_and_use_token` | `test_T14_*` |
| PR-14 corrections keep history | `ai_value` column + `review_actions` | `test_PR14_*` |
| PR-15 dispute reopens into review | edge DISPUTED → AWAITING_COORDINATOR_REVIEW | `test_T17_*` |
| PR-16 SLA alerts | – | Not built |
| PR-17 audit write failure aborts the transition | same transaction in `Workflow.transition` | `test_T20_*` |
