
# TrustGrid Architecture

## 1. Purpose

TrustGrid is a distributed-computing coordination platform.

It allows independent workers to execute computational tasks while a central coordinator manages scheduling, validates returned results, tracks reputation, and detects potentially dishonest behavior.

Workers are treated as untrusted participants.

The coordinator owns the authoritative state of jobs, tasks, leases, validation decisions, and credits.

## 2. High-level architecture

```text
                  +-----------------------+
                  |       Job Owner       |
                  +-----------+-----------+
                              |
                              | Job creation
                              v
                  +-----------------------+
                  |   Django Coordinator  |
                  |                       |
                  | Accounts              |
                  | Jobs                  |
                  | Scheduler             |
                  | Validation            |
                  | Reputation            |
                  | Ledger                |
                  | Fraud                 |
                  +-----------+-----------+
                              |
                +-------------+-------------+
                |                           |
                v                           v
       +----------------+          +----------------+
       |   PostgreSQL   |          |     Redis      |
       | Persistent     |          | Shared cache   |
       | coordinator    |          | and throttling |
       | state          |          |                |
       +----------------+          +----------------+
                              ^
                              |
                       Worker API calls
                              |
                +-------------+-------------+
                |             |             |
                v             v             v
           +---------+   +---------+   +---------+
           | Worker  |   | Worker  |   | Worker  |
           |   A     |   |   B     |   |   C     |
           +---------+   +---------+   +---------+
```

Workers communicate with the coordinator through HTTP APIs.

PostgreSQL is the authoritative persistent state store. Redis provides shared caching where configured.

## 3. Coordinator applications

### 3.1 Accounts

Responsibilities:

- Owner management.
- Worker registration.
- API-key generation.
- API-key hashing and verification.
- Worker authentication.
- Worker status management.
- Heartbeat authentication.

Worker API keys are returned during registration and stored as hashes rather than plaintext secrets.

Workers are associated with an owner.

Worker states include:

- ACTIVE
- OFFLINE
- SUSPENDED
- REVOKED

### 3.2 Jobs

A Job represents a submitted unit of computational work.

A Job contains multiple Tasks.

Responsibilities:

- Job creation.
- Input metadata validation.
- Task creation.
- Replication-factor validation.
- Job lifecycle management.

Job states include:

- PENDING
- ACTIVE
- COMPLETE
- FAILED

Task and job lifecycle changes are handled by service functions rather than being implicitly performed in serializers.

### 3.3 Scheduler

The scheduler is responsible for:

- Selecting eligible pending tasks.
- Creating task instances.
- Assigning workers.
- Managing lease expiration.
- Accepting heartbeats.
- Processing result submissions.
- Recovering expired work.
- Updating worker liveness.

Task leasing uses PostgreSQL transactions and row-level locking.

`SELECT FOR UPDATE SKIP LOCKED` allows concurrent workers to claim different eligible tasks without waiting for one another to claim the same pending row.

The scheduler also uses database constraints to prevent duplicate active task instances.

### 3.4 Validation

The validation application determines whether independently submitted results agree.

Validation includes:

- Result comparison.
- Platform-class separation.
- Quorum evaluation.
- Dissenting result identification.
- Golden-task assignment and evaluation.

Results are compared within compatible platform classes.

The system does not blindly combine results produced under different platform execution characteristics.

A validation decision can be:

- PENDING
- ACCEPTED
- DISPUTED

Multiple competing quorum clusters can result in a disputed decision.

### 3.5 Reputation

The reputation application tracks worker trust.

Reputation changes are associated with persisted validation outcomes and execution records.

The service layer checks worker ownership and execution state before applying reputation changes.

Reputation events are idempotent to prevent repeated processing from applying duplicate score changes.

### 3.6 Ledger

The ledger application records credit transactions.

Credits are associated with validated execution outcomes rather than unverified worker submissions.

The system is designed to prevent duplicate credit processing.

### 3.7 Fraud

The fraud application provides:

- Worker risk features.
- Statistical risk scoring.
- Anomaly detection.
- Risk assessment persistence.
- Administrative assessment listing and detail.
- Administrative fraud reviews.

The fraud system combines historical worker behavior and anomaly signals.

Administrative reviews preserve review history and protect against unauthorized reviewer identity spoofing.

### 3.8 Telemetry and dashboard

The project contains `telemetry` and `dashboard` Django application packages.

Their existence does not imply a complete production monitoring or dashboard deployment.

Prometheus, Grafana, and a complete operator dashboard remain future integration work unless separately implemented.

## 4. Worker architecture

The `worker` package contains the worker-side execution components.

| File | Responsibility |
|---|---|
| `client.py` | Coordinator HTTP communication |
| `config.py` | Worker configuration |
| `executor.py` | Task execution |
| `runner.py` | Worker execution workflow |
| `tasks/registry.py` | Registered task lookup |
| `tasks/builtins.py` | Built-in task implementations |

The worker authenticates using its API key.

Its execution flow is:

1. Authenticate with the coordinator.
2. Request a task lease.
3. Receive task input and lease metadata.
4. Resolve the registered task implementation.
5. Execute the task.
6. Submit the result with the required nonce.
7. Repeat the process.

Workers must not execute arbitrary Python code supplied through job input.

Only explicitly registered task implementations are executable.

## 5. Task execution lifecycle

### Task lifecycle

The primary task states include:

- PENDING
- ACTIVE
- VALIDATING
- NEEDS_MORE_REPLICAS
- COMPLETE
- NEEDS_REVIEW

Exact transitions are controlled by scheduler and validation service functions.

### Task instance lifecycle

Task instances represent individual worker executions.

Relevant states include:

- LEASED
- RUNNING
- SUBMITTED
- VALID
- INVALID
- EXPIRED
- ABANDONED

A task instance is associated with a task and worker.

Each lease has a nonce and expiration timestamp.

The nonce binds a result submission to its specific task instance and protects against replay.

## 6. Result validation flow

```text
          Task created
               |
               v
       Scheduler leases task
               |
               v
        Worker executes task
               |
               v
        Worker submits result
               |
               v
       Submission verification
               |
               v
       Result comparison
               |
          +----+----+
          |         |
          v         v
       Agreement  Disagreement
          |         |
          v         v
       Quorum?    More replicas /
          |       review decision
      +---+---+
      |       |
      v       v
    Yes      No
      |       |
      v       v
  Accept    Continue validation
  result    or dispute
      |
      v
 Reputation and credit processing
```

A result is not trusted merely because a worker submitted it.

The coordinator checks the persisted execution, worker ownership, lease state, and nonce before accepting a submission.

## 7. Persistence and infrastructure

### PostgreSQL

PostgreSQL stores:

- Owners and workers.
- Jobs and tasks.
- Task instances.
- Validation decisions.
- Golden-task assignments.
- Reputation events.
- Credit transactions.
- Fraud assessments and reviews.

PostgreSQL is also used as the scheduler's persistent work queue.

The scheduler relies on transactions, row locks, and database constraints for concurrency correctness.

### Redis

Redis is used as the shared cache backend when `TRUSTGRID_CACHE_URL` is configured.

Production configuration requires a shared Redis cache for rate limiting.

Development and tests can use Django's local-memory cache when Redis is not configured.

Redis is not the authoritative store for jobs, tasks, or execution results.

### Docker Compose

The development Compose configuration provides:

- PostgreSQL 16 Alpine.
- Redis 7 Alpine.
- Persistent Docker volumes.
- Health checks.
- Local host ports.

## 8. API security

The API uses:

- Worker Bearer authentication.
- Session and Basic authentication for administrative endpoints.
- Administrative permission checks.
- Worker and owner status checks.
- Scoped rate limiting.
- Nonce-based replay protection.

Configured rate-limit scopes:

| Scope | Default rate |
|---|---|
| `worker_heartbeat` | 60/min |
| `worker_lease` | 30/min |
| `worker_submit` | 60/min |
| `admin_register` | 10/hour |
| `admin_job_create` | 30/hour |
| `fraud_read` | 60/min |
| `fraud_review` | 20/hour |

Rates can be overridden through environment variables.

DRF throttling is best-effort and should not be treated as an atomic financial or security quota.

## 9. Concurrency design

The scheduler uses PostgreSQL as the coordination mechanism.

Important design choices:

- Transactions protect multi-step state changes.
- Row-level locks protect critical records.
- `SKIP LOCKED` supports concurrent task acquisition.
- Unique constraints prevent duplicate active instances.
- Lease expiration permits recovery from abandoned work.
- Conditional updates protect important lifecycle transitions.
- Idempotent services prevent repeated processing from duplicating effects.

The benchmark suite measures throughput and observed lock contention under different worker counts.

## 10. Trust boundaries

Trusted components:

- Coordinator application.
- Coordinator database.
- Registered task implementation definitions.
- Administrative authorization.

Untrusted components:

- Worker processes.
- Worker-reported results.
- Worker timing and liveness claims.
- Worker network connections.

The coordinator verifies results and execution state rather than trusting worker claims.

## 11. Future architecture extensions

The following are not claimed as fully implemented:

- Dedicated adversarial worker simulator.
- Distributed artifact storage such as MinIO.
- Prometheus and Grafana integration.
- Production dashboard experience.
- Multi-region coordinator deployment.
- Worker fleet orchestration and packaging.

These can be introduced without changing the core principle that the coordinator owns authoritative task and validation state.
