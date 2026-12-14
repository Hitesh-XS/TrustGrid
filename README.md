# TrustGrid

TrustGrid is an untrusted distributed-computing coordination platform.

It distributes computational tasks across independently operated workers, validates submitted results through replication and quorum, tracks worker reputation, and detects potentially dishonest or unreliable workers.

The coordinator does not blindly trust worker submissions.

## Project goals

- Distribute computation across independent workers.
- Detect dishonest, unreliable, and faulty workers.
- Verify results through replication and quorum.
- Maintain worker reputation and credits.
- Use golden tasks to evaluate worker reliability.
- Detect suspicious worker behavior using statistical and ML-based fraud analysis.
- Recover from worker failures, expired leases, and network interruptions.
- Measure scheduler throughput and database contention.

## Technology stack

| Component | Technology |
|---|---|
| Language | Python 3.12 |
| Backend | Django 5.2 |
| API | Django REST Framework |
| Database | PostgreSQL 16 |
| Shared cache | Redis 7 |
| Worker HTTP client | HTTPX |
| ML fraud detection | scikit-learn |
| Testing | pytest, pytest-django |
| Linting and formatting | Ruff |
| Infrastructure | Docker Compose |

## Architecture

TrustGrid consists of three conceptual layers.

### 1. Coordinator

The Django coordinator manages:

- Owners and worker registration.
- API-key authentication.
- Job and task creation.
- Task leasing and lease expiration.
- Heartbeats and worker liveness.
- Result submission and validation.
- Replication and quorum decisions.
- Golden-task assignment.
- Worker reputation and credits.
- Fraud assessment and administrative review.
- API abuse protection.

### 2. Worker agent

The Python worker package provides:

- Coordinator API communication.
- Worker configuration.
- Task execution.
- A pre-registered task implementation registry.
- Built-in deterministic task implementations.
- Task execution and result submission workflow.

Workers execute registered task implementations rather than arbitrary job-supplied Python code.

### 3. Infrastructure

- PostgreSQL stores persistent coordinator state.
- Redis provides shared caching for production rate limiting.
- Docker Compose runs the local database and Redis services.
- pytest exercises service behavior, API behavior, and concurrency.

## Coordinator applications

| Application | Responsibility |
|---|---|
| `accounts` | Owners, workers, API keys, authentication, registration |
| `jobs` | Job creation and task management |
| `scheduler` | Task leasing, heartbeats, result submission, recovery |
| `validation` | Result comparison, quorum, golden tasks |
| `reputation` | Worker trust and reputation events |
| `ledger` | Credit transactions |
| `fraud` | Risk scoring, anomaly detection, fraud assessments and reviews |
| `telemetry` | Telemetry-related functionality |
| `dashboard` | Dashboard application package |

## Security model

TrustGrid assumes workers are untrusted.

Important protections include:

- Hashed worker API keys.
- Bearer-token worker authentication.
- Worker ownership and status checks.
- Task-instance ownership verification.
- Nonce-based replay protection.
- Lease expiration and recovery.
- Atomic task leasing.
- Database constraints and transactional service operations.
- Administrative authorization for sensitive endpoints.
- Fraud-review audit history.
- Scoped API rate limiting.
- Redis-backed shared cache configuration in production.
- Production settings validation.

Workers must execute only pre-registered task implementations.

Never execute arbitrary code supplied by a job submitter on a worker machine.

## Local development

### Requirements

Install:

- Python 3.12
- Docker Desktop
- Git
- PowerShell (Windows instructions below)

### 1. Create and activate the virtual environment

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```powershell
pip install -r requirements.txt -r requirements-dev.txt
```

### 3. Configure environment variables

Create a local `.env` file based on `.env.example`.

Set a strong local database password:

```dotenv
TRUSTGRID_DB_PASSWORD=your-local-database-password
TRUSTGRID_CACHE_URL=redis://127.0.0.1:16379/1
```

Do not commit `.env` or production secrets.

### 4. Start infrastructure

```powershell
docker compose up -d db redis
```

Check PostgreSQL:

```powershell
docker exec trustgrid-postgres pg_isready -U trustgrid -d trustgrid
```

Check Redis:

```powershell
docker exec trustgrid-redis redis-cli ping
```

Redis should return:

```text
PONG
```

### 5. Apply database migrations

```powershell
python .\coordinator\manage.py migrate
```

### 6. Run Django checks

```powershell
python .\coordinator\manage.py check
```

### 7. Create an administrative account

```powershell
python .\coordinator\manage.py createsuperuser
```

### 8. Run tests

```powershell
pytest -q
```

### 9. Run code quality checks

```powershell
ruff check .
ruff format --check .
```

## API overview

The coordinator exposes endpoints for:

| Endpoint | Purpose |
|---|---|
| `/api/workers/register/` | Worker registration |
| `/api/admin/workers/` | Administrative worker registration |
| `/api/jobs/` | Job creation |
| `/api/worker/heartbeat/` | Worker heartbeat |
| `/api/worker/tasks/lease/` | Lease the next available task |
| `/api/worker/tasks/<instance_id>/submit/` | Submit a task result |
| `/api/admin/fraud/assessments/` | List fraud assessments |
| `/api/admin/fraud/assessments/<id>/` | Retrieve an assessment |
| `/api/admin/fraud/assessments/<id>/reviews/` | Create an administrative fraud review |

Administrative endpoints require appropriate administrative authentication. Worker endpoints use worker authentication.

## Performance benchmarks

TrustGrid includes a PostgreSQL-backed benchmark runner.

Run:

```powershell
python .\benchmarks\run_benchmarks.py
```

Options:

```powershell
python .\benchmarks\run_benchmarks.py --iterations 10 --warmups 2 --tasks-per-job 100
```

The benchmark runner measures job creation, task execution, concurrent scheduling, golden-task selection, result submission, and PostgreSQL lock contention.

See [docs/performance.md](docs/performance.md).

## Documentation

| Document | Description |
|---|---|
| [Production deployment](docs/deployment.md) | Production Docker deployment, HTTPS configuration, worker deployment, and operations |
| [End-to-end demonstration](docs/demo.md) | Running the replicated worker workflow and inspecting its results |
| [Architecture](docs/architecture.md) | System components and execution flow |
| [Invariants](docs/invariants.md) | Correctness and lifecycle requirements |
| [Threat model](docs/threat-model.md) | Adversaries, defenses, and limitations |
| [Performance](docs/performance.md) | Benchmark methodology and observations |
| [Backup and recovery](docs/backup-recovery.md) | PostgreSQL backup, verification, and restore testing |
| [Operations runbook](docs/operations.md) | Service operation, worker recovery, troubleshooting, and deployment requirements |

## Development roadmap

| Phase | Scope | Status |
|---|---|---|
| 0 | Environment and project foundation | Completed |
| 1 | Coordinator core and task management | Completed |
| 2 | Worker agent and deterministic execution | Completed |
| 3 | Replication, validation, and credits | Completed |
| 4 | Reliability and worker recovery | Completed |
| 5 | Golden tasks, adversaries, and reputation | Completed |
| 6 | ML-based fraud detection | Completed |
| 7 | Scale benchmarks and observability | Completed |
| 8 | Security hardening, documentation, and demonstration | Completed |

## Current project status

TrustGrid has an implemented Django coordinator, worker execution package, PostgreSQL-backed scheduler, validation and reputation systems, fraud detection, benchmark tooling, security hardening, and operational documentation.

The current test suite contains **522 passing tests**.

The project's quality checks have passed:

- Django system checks.
- Migration consistency checks.
- Ruff linting.
- Ruff formatting verification.
- Full pytest suite.

The following are future extensions rather than claimed completed features:

- A standalone distributed worker deployment and packaging workflow.
- A dedicated adversarial network simulator.
- A production dashboard experience.
- Prometheus and Grafana integration.
- Distributed artifact storage.
- Multi-region coordinator deployment.

## Important limitations

- A colluding majority can defeat a simple quorum.
- Platform-specific numerical behavior requires suitable comparison policies.
- Registration limits reduce but do not eliminate Sybil attacks.
- DRF throttling is best-effort abuse protection, not a strict atomic quota mechanism.
- Production deployment still requires deployment-specific operational security, monitoring, backup retention, and recovery procedures.
- The production Compose configuration provides a single-host deployment baseline; monitoring, secure secret management, off-host backups, and tested recovery remain operator responsibilities.

TrustGrid is an actively developed distributed-computing project.
