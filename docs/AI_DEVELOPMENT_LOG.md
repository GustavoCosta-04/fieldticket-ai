# AI Development Log

The Final Project asks for a record of material AI assistance. This log follows the rules in
Solution Design Report §8.7 E. For each entry, record:

- the task,
- the tool used,
- what was accepted,
- what was revised or rejected, and why,
- how it was verified.

---

## Entry 1: Phase 0 control foundation

**Tool:** Claude (Claude Code, desktop app)

**Task:** Build the Phase 0 components from the design report: C15 roles, C14 hash-chained
audit log, C7 case store, and the C8 guarded state machine. Write the Phase 0 gate tests:
T-08/T-09, T-15, T-19, T-20, and T-21.

**Inputs given to the AI:** Assignment 2 report, mainly the §7.3 state model, §7.4
information structures, §7.6 processing rules, §7.7 error handling, and §8.2/§8.5/§8.7. No
real data or credentials were shared.

**What was generated:** All files in `src/fieldticket/`, `tests/`, the README, and this
skeleton.

**Design choices made during implementation (not spelled out in the report):**

- The state model is an explicit edge table. Each edge names the Action a role must hold, so
  C8 and C15 share one permission matrix.
- §7.3 lists `PENDING_CLARIFICATION` as entered by "Coordinator, or C8". Phase 0 allows only
  the Coordinator edge. The automatic C8 route will be added with the field-blocking rule in
  Phase 3.
- An approval can only be used by the person who recorded it, and only once.
- The exception-invoice step (`EXCEPTION_HELD → AWAITING_INVOICE_APPROVAL`) is gated by the
  Operations Manager role but does not create a separate ApprovalRecord. The audit event
  records who did it. Every invoice still needs a full ApprovalRecord before release.

**Problems found and fixed:**

- The end-to-end test first expected 19 transitions. The path actually has 18 steps. The
  test was wrong, not the code, so the test was corrected.
- One shell command written during verification pointed a backup file at the drive root. A
  safety check blocked it before it ran, and it was rewritten to use a temp folder.

**How it was verified:**

- `pytest`: 474 tests pass.
- Two bugs were planted on purpose to check the tests can fail:
  - letting a Coordinator approve warranties made 3 tests fail,
  - turning off the approval check made 7 tests fail.

  Both bugs were then reverted.
- The expected role matrix in `test_identity.py` is typed out separately from the code, so
  the tests do not just copy the implementation (§8.7 E5).
- `python -m fieldticket.demo` shows the blocked and allowed actions and detects a tampered
  audit entry.

**Developer review (Gustavo):** I chose to start with the controls instead of the AI, because
my Assignment 2 design says the review gates and audit log come first (§8.1). Phase 0 follows
the design's state model (§7.3), and the exit criteria from §8.2 are covered by tests. I accepted the choice to put the code in its own folder, so my course files and
assignment PDFs are not published with it. I paused the project after this phase.

---

## Entry 2: Phases 1–6, web UI, evidence (2026-12-06)

**Tool:** Claude (Claude Code, desktop app), with the developer choosing scope and approach.

**Task:** Build the rest of the bounded prototype from the Assignment 2 design: intake and
document store (C1, C2), AI extraction with a manual fallback (C3, C4), coordinator review (C11),
refrigerant hold, reconciliation (C5), Operations Manager decisions (C12), invoice composer (C6),
release tokens and a mock ERP (C13), and a web UI for all four roles. Also synthetic sample data,
the tests, an extraction evaluation script, a scripted UI walkthrough, and the diagrams.

**Decisions made by the developer before work started:**

- Build both a real Claude extractor and an offline simulated mode, so the demo and tests run
  without an API key.
- Deliver the report as an editable Word document plus a PDF.
- Use synthetic data only.

**Design changes made during implementation (also listed in the report):**

| Change | Why |
|---|---|
| Work queues (C9) are computed from case status instead of a separate tasks table | A task list could drift out of sync with the case it points to. Computing it from status keeps "one open task per gated state" (I-5) true automatically. |
| Business rules (PR-04, PR-05, PR-07, PR-09, PR-11, PR-12) became conditions on state-machine edges | A test showed that a coordinator calling the state machine directly could skip the Operations Manager on a warranty match. The rule lived only in the service method. As edge conditions, the rules hold for every caller. |
| Exception approval: the OM approves, but cannot edit the invoice | Keeps the prototype small. Editing would need its own review path. |
| Warranty credit covers parts only; tax applies to parts only | The design did not specify these. They are stated as assumptions and are configurable. |
| Login is a demo identity picker | Real authentication is out of scope. Every action is still role-checked on the server. |

**Problems found and fixed:**

- **Rule bypass (above).** It was found by the test `test_PR09_*`, which failed against the first
  version.
- **Sample generator bug.** One ticket's "work performed" text ran past the image edge, so its
  source box went beyond the image. The extraction validator rejected the whole batch, as rule
  PR-03 says it should. The fix was in the generator (shorter text, boxes clamped to the image),
  not in the validator. It was found by the UI walkthrough check for T11.
- **Refrigerant release was rejected by its own new rule.** The quantity was written inside the
  transition, after the rule had already checked that it was missing. It now records the value
  first, as a logged review action, and then releases the hold.
- **Bad code generated and caught in review:** a garbled `raise` line in `invoicing.py`, a
  placeholder line in a release-token test, and a shell command that waited on input and hung.
  All were corrected before running.
- **A flaky test, found by GitHub CI after the first push.** A generated tamper test set the first
  character of a stored hash to "f". When the hash already started with "f" (1 run in 16),
  nothing changed and the test failed. It now really simulates the attack its description
  claims: edit an event, correctly recompute its hashes, and check that the next link still
  breaks. Afterwards the full suite was run 15 times in a row, and every run passed.
- **UI issues found while walking through the app in a browser:** login buttons had no
  accessible name; after a dispute the client was sent to a page they are no longer allowed to
  see; the "not ready" message listed every unreviewed field separately.

**How it was verified:**

- `pytest`: 550 tests pass, including after a clean install in a fresh virtual environment
  without the `anthropic` package.
- Three bugs were planted on purpose to check the tests can fail:
  - removing the PR-09 rule made 3 tests fail,
  - rounding tax down made 2 tests fail,
  - turning off output validation made 18 tests fail.

  All were reverted.
- Invoice expected values in the tests were worked out by hand and written into the test
  comments, not copied from the program's output.
- `scripts/demo_walkthrough.py` drives the real UI in Microsoft Edge: 16 of 16 checks pass.
- Not verified: real Claude extraction accuracy (needs an API key; the evaluation script is
  ready), and anything in the "Not built" rows of `docs/TRACEABILITY.md`.

**Developer review (Gustavo):** The scope and the main decisions were mine:

- Build both a real Claude extractor and an offline simulated mode, so the project can be
  demonstrated and tested without paying for API calls.
- Use synthetic data only. I did not want real client tickets in a public repository.
- Deliver the report as an editable Word document plus a PDF, so I can edit it in my own words.
- Publish the repository publicly on my GitHub account, and record a captioned demo video.

I agree with the design changes in the table above. The most important one is moving the business
rules onto the state-machine edges. A test showed that the first version let a coordinator skip
the Operations Manager on a warranty, which is exactly the kind of gap my requirements (NFR-11,
NFR-12) were written to prevent. I also agree with how the report presents the extraction
results: the simulated outputs show that the pipeline works, not how accurate Claude is, and the
report does not claim more than that.

What I would still do before using this outside the course:

- Run the real Claude evaluation.
- Test it on real, authorized tickets from the contractor I interviewed.
- Replace the demo login with real authentication.
