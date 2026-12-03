# TrustGrid architecture

## Purpose

TrustGrid is a volunteer distributed-compute network.

A Django coordinator divides jobs into tasks, leases
task instances to untrusted workers, validates returned
results, and tracks worker trust.

## Main components

### 1. Coordinator

Django + Django REST Framework.

Responsibilities:

- Worker registration
- Job and task management
- Scheduling
- Result validation
- Reputation management
- Credits
- Telemetry
- Dashboard

### 2. Worker agent

A Python application that:

- Registers with the coordinator.
- Polls for available tasks.
- Downloads task inputs.
- Executes pre-registered task types.
- Sends heartbeats.
- Submits results.

### 3. Simulator

An asyncio-based virtual worker network.

It simulates:

- Honest workers
- Faulty workers
- Malicious workers
- Slow workers
- Flaky workers
- Colluding workers

The simulator communicates with the real coordinator API.

### 4. PostgreSQL

Stores coordinator state and acts as the task queue.

Concurrent leasing will use PostgreSQL row locking
with SKIP LOCKED.

### 5. Artifact storage

Initially local disk storage.

MinIO can be introduced later.

### 6. Telemetry

Structured events initially.

Prometheus, Grafana, and Parquet analytics later.

## Coordinator Django apps

| App | Responsibility |
|---|---|
| accounts | Worker/owner identities and API keys |
| jobs | Jobs, task shards, task types |
| scheduler | Leases, deadlines, heartbeats |
| validation | Quorum and result comparators |
| reputation | Trust and adaptive replication |
| ledger | Double-entry credits |
| telemetry | Metrics and event logs |
| dashboard | Admin and HTMX dashboard |

## Key design choices

- Workers pull tasks using outbound HTTPS.
- PostgreSQL acts as the queue.
- Kafka and RabbitMQ are not required.
- Background loops begin as Django management commands.
- Workers execute only pre-registered task implementations.
- The simulator exercises the real coordinator API.

## Phase boundary

Phase 0 contains only:

- Project skeleton
- Django app shells
- PostgreSQL service
- Testing and linting tools
- Documentation

Business models and APIs are Phase 1 work.