# MACHINEMIND — Collective Repair Intelligence (MVP)

A focused prototype for small manufacturing units. It records maintenance incidents,
keeps each factory's full case history private, and lets a factory explicitly approve
a sanitized case for a shared learning bank.

## MVP scope
- Two demo factories: Factory A and Factory B
- Private incident history per factory
- Explicit approval before a sanitized case enters shared memory
- Similar-case retrieval from private and shared Hindsight banks
- Outcome recording (worked / did not work / inconclusive)
- Clear evidence labels; no autonomous machine control

## Architecture
- FastAPI backend
- SQLite for application records and sharing approvals
- Hindsight for persistent private and collective memory
- Plain HTML/CSS/JS interface

Each factory gets a separate Hindsight bank (`mm_factory_a`, `mm_factory_b`).
Approved sanitized cases are retained in `mm_collective`. The application does not
copy private bank contents into the collective bank automatically.

## Run locally

1. Create a virtual environment:
   ```bash
   python -m venv .venv
   # Windows: .venv\\Scripts\\activate
   # macOS/Linux:
   source .venv/bin/activate
   ```
2. Install:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env`.
4. Start Hindsight separately. Follow the official Hindsight documentation:
   https://hindsight.vectorize.io/
   For a local installation, the Hindsight docs describe `pip install hindsight-all`
   followed by `hindsight-api`.
5. Run:
   ```bash
   uvicorn app.main:app --reload
   ```
6. Open http://127.0.0.1:8000

If Hindsight is not running, the UI still lets you inspect the app and records cases
in SQLite, but memory-powered recall/retain will be marked unavailable. Set
`REQUIRE_HINDSIGHT=true` when you want the API to fail closed unless Hindsight works.

## Demo flow
1. Select Factory A and report an incident.
2. Open Factory A's case and mark its outcome.
3. Approve a sanitized version for collective sharing.
4. Switch to Factory B and search for a similar issue.
5. The result should show whether the evidence came from Factory B's private bank
   or the collective bank.

## Important safety and privacy boundaries
- This is a demo, not a certified maintenance system.
- Technicians must follow site procedures and equipment manuals.
- Recommendations are informational and must be reviewed by qualified personnel.
- Only share cases with authorization. Sanitization is not a guarantee of anonymity.
- Do not enter customer names, factory secrets, personal data, credentials, or sensitive
  production settings into the demo.
- For a real pilot, add authentication, authorization, encryption, retention controls,
  audit logs, tenant isolation tests, and a formal privacy review.

## Hindsight operations
The backend uses the official Python client:
- `retain()` to store private incidents and approved shared cases
- `recall()` to retrieve relevant experience

The first MVP intentionally avoids automatic cross-company sharing and avoids presenting
unverified model-generated repair instructions as authoritative.
