# TrustGrid project instructions for coding agents

## Project goal

Build a volunteer/distributed compute coordinator that accepts
results from untrusted workers and validates them.

The coordinator is Django; workers and the simulator are
separate Python components.

## Non-goals for v1

- No money, tokens, or blockchain.
- No arbitrary code execution supplied by job submitters.
- No GPU support or WAN/NAT traversal work.
- Do not claim protection against a colluding majority of workers.

## Development commands

- Start database: docker compose up -d db
- Django checks: python coordinator/manage.py check
- Migrations: python coordinator/manage.py migrate
- Tests: pytest
- Lint: ruff check .
- Format check: ruff format --check .

## Invariants — never violate

1. A task is complete only after a quorum of valid,
   agreeing instances exists in one platform class.

2. A worker must never hold two live instances of the same task.

3. Credit is granted at most once per task instance,
   and only for valid instances.

4. Lease expiry is idempotent.

5. A late submission for an expired instance may be
   retained for statistics but must not change a
   decided outcome.

6. A result is bound to its task-instance ID and nonce;
   replays are rejected.

## Security and correctness rules

- Never execute arbitrary job-submitter code on workers.
- Never log API keys or secrets.
- Store only API-key hashes.
- Every authenticated endpoint must have explicit
  authorization and rate limiting.
- Every state transition must have a test.
- Keep task types pre-registered and version-pinned.
- Do not award credits before validation.
- Do not slash reputation based on one ordinary
  floating-point disagreement.

## Engineering style

- Python 3.12.
- Type hints for new code.
- Small functions and focused vertical slices.
- Add tests before or alongside implementation.
- Keep model state transitions explicit.
- Run pytest, Ruff lint, and Ruff format checks
  before committing.
- Review concurrency, authentication, replay handling,
  and result validation separately from implementation.