# TrustGrid

TrustGrid is an untrusted distributed computing network.

It allows independent workers to execute computational
tasks and return their results to a central coordinator.

The coordinator validates results instead of blindly
trusting worker submissions.

## Project goals

- Distribute computation across independent workers.
- Detect dishonest or unreliable workers.
- Verify task results using redundancy and quorum.
- Maintain worker reputation.
- Reduce verification overhead using adaptive replication.
- Handle worker failures and network interruptions.
- Measure performance and fraud detection.

## Technology stack

- Python 3.12
- Django 5.2 LTS
- Django REST Framework
- PostgreSQL 16
- Docker
- pytest
- Ruff
- asyncio
- scikit-learn / LightGBM (later phases)

## Architecture

TrustGrid contains three major components:

1. Coordinator:
   Django backend responsible for scheduling,
   task management, validation, and reputation.

2. Worker:
   Python agent that registers, leases tasks,
   executes computation, and submits results.

3. Simulator:
   asyncio-based virtual worker network used
   to test honest and malicious worker behavior.

## Development environment

Install:

- Python 3.12
- Git
- Docker Desktop
- PyCharm

Create virtual environment:

    py -3.12 -m venv .venv

Activate:

    .\.venv\Scripts\Activate.ps1

Install dependencies:

    pip install -r requirements.txt -r requirements-dev.txt

Start PostgreSQL:

    docker compose up -d db

Run Django checks:

    python coordinator/manage.py check

Run migrations:

    python coordinator/manage.py migrate

Run tests:

    pytest

Run lint:

    ruff check .

Check formatting:

    ruff format --check .

## Development phases

Phase 0: Environment and project skeleton

Phase 1: Coordinator core and single-replica execution

Phase 2: Worker agent and deterministic task execution

Phase 3: Redundancy, validation, and credits

Phase 4: Reliability and worker churn

Phase 5: Adversaries, golden tasks, and reputation

Phase 6: ML-based fraud detection

Phase 7: Scale benchmarks and observability

Phase 8: Hardening, documentation, and demonstration

## Important security principle

Never execute arbitrary code supplied by a job submitter
on worker machines.

Workers execute only pre-registered task implementations.

## Current status

- Phases 0–6: Completed.
- Phase 7: Final performance and observability acceptance.
- Phase 8: Hardening, documentation, and demonstration.

TrustGrid is under active development.