# Security

This is a course prototype. It runs on synthetic data and is not meant to be exposed to the internet.

## What it does protect

- Every state change and every review, approval, or setting change is checked against the user's
  role on the server (`identity.py`, `workflow.py`). The web UI is not the security boundary.
- Approvals are single-use and tied to the person who made them. Invoices reach the (mock) ERP
  only with a single-use, short-lived release token.
- The audit log is append-only and hash-chained, so changes made directly in the database are
  detectable.
- Uploaded files are type-checked from their content, size-limited, and never overwritten.
- AI output is treated as untrusted input: validated against a schema and never used to build
  queries or change state directly.

## What it does not do (yet)

- **No real authentication.** The login page is a demo identity picker.
- No TLS, no encryption at rest, no rate limiting, no CSRF tokens.
- Secrets come from environment variables. Never commit an API key; `.env` is git-ignored.

## Reporting

Please open a GitHub issue for anything you find. Do not include real client data or credentials
in the issue.
