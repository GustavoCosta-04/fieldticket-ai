# Contributing

1. Create a branch for your change, and keep each change small.
2. Run `pytest` before opening a pull request. CI runs the same tests. If you change the UI,
   also run `python scripts/demo_walkthrough.py`.
   If you change the state machine, regenerate the diagrams with `python scripts/make_diagrams.py`.
3. **Gate tests are never removed or weakened.** These are the tests in
   `test_workflow_gates.py`, `test_rules_cannot_be_bypassed.py`, `test_audit.py`, and
   `test_identity.py`. If a design change
   needs a gate to change, update the Solution Design Report first and explain why in the
   pull request.
4. Business logic (prices, totals, warranty dates, thresholds, permissions, state changes) is
   deterministic code with unit tests. AI model output is untrusted input: it is validated and
   never used to change state directly.
5. Never commit real client data, credentials, or API keys. Register any new dataset in
   [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).
6. If an AI tool helped with the change, add an entry to
   [docs/AI_DEVELOPMENT_LOG.md](docs/AI_DEVELOPMENT_LOG.md).
