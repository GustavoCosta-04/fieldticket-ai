# FieldTicket AI

**AI-assisted field ticket extraction and warranty reconciliation for commercial HVAC contractors.**

A bounded, working prototype built for CEN 4010 (Final Project). A technician photographs a
handwritten service ticket. Claude reads it into a draft record. The dispatch coordinator checks
every field against the photo. Parts and warranty are checked against reference data, and
nothing is billed, credited, or sent to a client without a named, logged human approval.

![How one service ticket moves through FieldTicket AI](docs/diagrams/workflow.svg)

| | |
|---|---|
| **Demo video** | [Watch the 3-minute demo](https://cdn.jsdelivr.net/gh/GustavoCosta-04/fieldticket-ai@main/docs/demo/fieldticket-demo.mp4) (plays in the browser; normal path + exception paths, with captions). File: [`docs/demo/fieldticket-demo.mp4`](docs/demo/fieldticket-demo.mp4) |
| **Status** | Prototype complete (Phases 0–6 of the design). 550 automated tests and 16 UI walkthrough checks pass. |
| **Data** | Synthetic only: 20 generated tickets, a 24-part catalog, a 16-unit warranty registry. No real client data. |
| **AI** | Claude (`claude-opus-5-5`) vision with JSON-schema output, or an offline *simulated* mode for demos and tests. |
| **Stack** | Python 3.11, FastAPI + Jinja2, SQLite, pytest, Playwright (screenshots only). |
| **Report** | The Solution Design Report (PDF) is submitted separately; this repository is its implementation and evidence. |

---

## The problem

At small and mid-size commercial HVAC contractors (10–50 technicians), visits are still recorded on
paper tickets that the office re-types into the ERP days later. In a discovery interview, the owner
of an air conditioning company confirmed what that costs: invoices go out 5–10 business days after the work,
truck-stock parts go unbilled, warranty claims are missed because model and serial numbers are
illegible, and EPA Section 608 refrigerant records have gaps.

## What the prototype does

| Step | Who | What happens | Rule that cannot be skipped |
|---|---|---|---|
| 1 Submit | Technician | Uploads ticket photo (+ nameplate photo) | PNG/JPEG ≤ 5 MB, stored with SHA-256 |
| 2 Extract | AI (C3) | Claude returns each field with a confidence and a box on the image | Output is schema-checked; one bad field rejects the batch. Timeout → manual entry |
| 3 Review | Coordinator | Compares fields with the photo; accepts, corrects, rejects, or sends back | Fields < 80% or unreadable need their own decision; required fields must be validated |
| 4 EPA check | System | Refrigerant work without type and quantity → **hold** | Only a person can release the hold |
| 5 Reconcile | System + Coordinator | Parts vs catalog, equipment vs warranty registry (exact match) | Unmatched parts need a decision; coordinator **cannot** approve a warranty |
| 6 Warranty | Ops Manager | Approves or denies the warranty credit | Needs an approval record by the OM |
| 7 Invoice | System | Deterministic arithmetic; exception rules | The AI never computes money |
| 8 Approve | Coordinator / OM | Approves the invoice (OM only for exceptions) | Every invoice needs a named approval |
| 9 Release | ERP adapter (C13) | Single-use, 10-minute release token → mock ERP → client | No token, no post |
| Dispute | Client | Disputes a sent invoice | Case reopens and passes the same gates again |

## Architecture

The design combines two canonical pipelines from the course guide: **Document Intelligence**
(intake → extraction → review) and **Case and Workflow Intelligence** (case state, queues, approval
gates, audit). The core idea: *the AI proposes, rules and named people decide.*

![Solution architecture](docs/diagrams/architecture.svg)

Every status change goes through one guarded state machine (`workflow.py`). It has 19 statuses and
24 permitted transitions, with role checks, approval records, and business-rule conditions on the edges. Anything
else is rejected and written to the audit log. The diagram below is generated from the code.

![Case state machine](docs/diagrams/state_machine.svg)

| Component | Code | Responsibility |
|---|---|---|
| C1 Ticket Intake | `service.submit_ticket` | validate upload, create case + documents atomically |
| C2 Document Store | `documents.py` | immutable files, SHA-256, type sniffing |
| C3 GenAI Extraction | `extraction.py` | Claude or simulated extractor, output validation |
| C4 Fact Store | `facts.py` | candidate vs validated fields, review history |
| C5 Reconciliation | `reconciliation.py` | parts catalog (S2) and warranty registry (S3) checks |
| C6 Invoice Composer | `invoicing.py` | integer-cent arithmetic, exception flags, line origins |
| C7 Case Store | `cases.py` | one status + version per case |
| C8 Orchestrator + Gate | `workflow.py`, `service.py` | state machine, edge rules, system steps |
| C9 Queues | `service.queue()` | per-role work queues derived from case status |
| C11/C12 Workbenches | `web.py`, `templates/` | coordinator, OM, technician, and client screens |
| C13 ERP Adapter | `release.py` | release tokens, idempotent post to mock ERP |
| C14 Audit Record | `audit.py` | append-only, SHA-256 hash-chained event log |
| C15 Identity | `identity.py` | 4 human roles + system role, permission matrix |
| C10 SLA Monitor | – | not built (out of scope) |

## Quick start

Requires **Python 3.11+**.

```bash
git clone https://github.com/GustavoCosta-04/fieldticket-ai.git
cd fieldticket-ai
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m fieldticket.web --reset
```

Open <http://127.0.0.1:8000>, pick a demo user, and follow the [demo path](#demo-path).
`--reset` starts with an empty database (`var/`).

### Using real AI extraction (optional)

```bash
pip install -e ".[ai]"
export ANTHROPIC_API_KEY=...            # Windows PowerShell: $env:ANTHROPIC_API_KEY="..."
export FIELDTICKET_EXTRACTOR=claude     # Windows PowerShell: $env:FIELDTICKET_EXTRACTOR="claude"
python -m fieldticket.web --reset
```

Without a key, or if the provider times out, tickets fall back to manual entry. That is the
designed failure path (NFR-18), not a crash. All settings are listed in [`.env.example`](.env.example).

## Demo path

The app ships with 20 synthetic sample tickets, each built to show one situation:

| Sample | Shows |
|---|---|
| T01, T10, T12, … | clean ticket → routine invoice |
| **T03** | smudged serial → flagged; coordinator reads it from the nameplate photo → warranty match → OM decision |
| **T04**, T17 | refrigerant work, quantity blank → EPA hold until the technician enters it |
| **T05**, T19 | part not in the catalog → coordinator must price or exclude it |
| **T06** | 10.5 labor hours → exception invoice, OM only |
| **T07** | provider timeout → manual entry |
| T08 | no client signature → exception |
| T09 | serial not in the warranty registry → needs data |
| **T11** | AI *confidently* misreads a part number (0 → O) → not flagged, but caught by the catalog check |
| T15 | messy handwriting → many low-confidence fields |

1. **Maria A. (Technician)** → *Submit ticket* → choose **T03** → Submit.
2. **Dana K. (Coordinator)** → open the case. Hover a row to see its source on the image. Try
   *Mark ticket reviewed* (blocked), then *Accept all unflagged fields*, type the serial from the
   nameplate photo into *Equipment serial*, and mark it reviewed.
3. Bill the part, then *Finish check*. The warranty match goes to the Operations Manager.
4. **Sam R. (Ops Manager)** → approve the warranty. The invoice now carries a credit.
5. **Dana K.** → approve the invoice. It is posted to the mock ERP and sent.
6. **Bayview AP desk (Client)** → dispute it. The case returns to review.
7. **Sam R.** → *Settings & audit*: hash chain status and every rejected action.

A scripted version of this path (plus T04, T06, T07, T11) runs in a real browser and saves the
screenshots in [`docs/screenshots/`](docs/screenshots):

```bash
pip install -e ".[demo]"
python scripts/demo_walkthrough.py     # uses the installed Microsoft Edge; see the script header
```

The demo video is recorded the same way (`python scripts/record_demo.py`, needs ffmpeg on PATH).

## Tests and evidence

```bash
pytest                                                   # 550 tests, ~4 s
python scripts/evaluate_extraction.py --extractor simulated   # scoring pipeline check
python scripts/evaluate_extraction.py --extractor claude      # real model, 20 API calls (costs money)
```

| Evidence | Where |
|---|---|
| Gate tests: no transition outside the model (337 status pairs × 5 actors), roles, approvals | `tests/test_workflow_gates.py`, `tests/test_identity.py` |
| Business rules cannot be bypassed by calling the state machine directly | `tests/test_rules_cannot_be_bypassed.py` |
| Pipeline tests named by design test ID (T-01 … T-18) | `tests/test_pipeline.py` |
| Model output validation (PR-03) | `tests/test_extraction_validation.py` |
| Audit tamper detection | `tests/test_audit.py` |
| Web access rules over HTTP | `tests/test_web.py` |
| UI walkthrough, 16 checks + screenshots | `scripts/demo_walkthrough.py`, `docs/screenshots/` |
| Extraction scoring | `docs/evidence/` |
| Requirement → code → test map | [`docs/TRACEABILITY.md`](docs/TRACEABILITY.md) |

To check that the tests can actually fail, bugs were planted on purpose and then removed. Removing
the "warranty goes to the OM" rule failed 3 tests, wrong tax rounding failed 2, and turning off
output validation failed 18.

## Known limitations

- **Login is a demo identity picker, not authentication.** Roles are still enforced on the server
  for every action. A real deployment needs SSO and TLS (NFR-01).
- **AI accuracy has not been measured with the real model in this repository yet.** The simulated
  extractor replays hand-designed outputs, so it shows the pipeline works, not how accurate Claude
  is. Run the `--extractor claude` evaluation to measure it. Synthetic tickets are also cleaner
  than real ones.
- **Model confidence is self-reported** and not calibrated. T11 shows a confident misread that
  confidence alone does not catch. Coordinator review stays mandatory for every field.
- **The ERP is a mock table.** No ServiceTitan, FieldEdge, or QuickBooks integration.
- **Not built:** SLA/deadline alerts (C10), real manufacturer claim submission, data retention jobs
  (NFR-04), encryption at rest (NFR-01), uptime and usability measurements (NFR-10, NFR-14, NFR-15).
- **Pricing assumptions:** standard labor rate × hours, tax on parts only, and a warranty credit that
  covers parts. All of these are configurable by the Operations Manager.
- The audit chain cannot detect deletion of the *newest* events by itself. The admin page shows the
  chain head so it can be recorded outside the system.
- One SQLite connection, guarded by a lock. Fine for a demo, not for concurrent production load.

## Project documents

- [`docs/TRACEABILITY.md`](docs/TRACEABILITY.md): requirements → components → tests
- [`docs/AI_DEVELOPMENT_LOG.md`](docs/AI_DEVELOPMENT_LOG.md): how AI was used, what was accepted, changed, or rejected
- [`docs/DATA_SOURCES.md`](docs/DATA_SOURCES.md): data-source register (synthetic data only)
- [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`SECURITY.md`](SECURITY.md) · [`LICENSE`](LICENSE) (MIT)

## Repository layout

```
src/fieldticket/      application (one module per design component)
  templates/, static/ web UI
tests/                pytest suite
scripts/              sample generator, evaluation, UI walkthrough, diagrams
sample_data/          synthetic tickets (+ ground truth) and reference data
docs/                 diagrams, screenshots, evidence, traceability, AI log, data register
```
