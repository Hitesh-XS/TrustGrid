# TrustGrid Operations Runbook

## 1. Purpose

This document describes routine operation, maintenance, worker recovery, deployment boundaries, and incident response for TrustGrid.

It complements:

- [Architecture](architecture.md)
- [Invariants](invariants.md)
- [Threat model](threat-model.md)
- [Backup and recovery](backup-recovery.md)
- [Performance](performance.md)

## 2. Local service infrastructure

TrustGrid's Docker Compose configuration provides:

- PostgreSQL 16
- Redis 7

Start services from the project root:

```powershell
docker compose up -d
```

Check service health:

```powershell
docker compose ps
```

Inspect logs:

```powershell
docker compose logs --tail 100 db redis
```

Stop services:

```powershell
docker compose down
```

Do not use `docker compose down -v` for routine shutdown. Removing volumes can destroy persistent database and Redis data.

The current Compose configuration is intended for local development infrastructure. It does not deploy Django, worker processes, a reverse proxy, or TLS termination.

## 3. Start the coordinator

Activate the project's virtual environment and ensure the database and Redis services are healthy.

Run database migrations:

```powershell
python .\coordinator\manage.py migrate
```

Run Django's system check:

```powershell
python .\coordinator\manage.py check
```

For local development only:

```powershell
python .\coordinator\manage.py runserver
```

Django's development server is not a production application server. Production deployment requires a supported WSGI or ASGI server and an appropriately configured reverse proxy or load balancer.

## 4. Worker heartbeat and recovery

### 4.1 Current timing configuration

The current defaults are:

| Setting | Value |
|---|---:|
| Worker stale threshold | 60 seconds |
| Task lease duration | 60 seconds |
| Worker activity touch cutoff | 15 seconds |
| Heartbeat API throttle | 60 requests/minute |

These settings are configurable where supported by the application.

### 4.2 Recovery command

TrustGrid provides:

```powershell
python .\coordinator\manage.py mark_stale_workers
```

The command:

1. Marks workers with stale heartbeat activity as offline.
2. Recovers unfinished task leases belonging to offline workers.
3. Makes eligible tasks available for subsequent scheduling.
4. Reports the number of workers and task leases processed.

The operation is designed to be safe to repeat.

Django does not execute this command automatically. An external scheduler must invoke it periodically.

### 4.3 Windows Task Scheduler

For a Windows development or single-host deployment:

1. Open Windows Task Scheduler.
2. Create a scheduled task named `TrustGrid Worker Recovery`.
3. Configure it to run whether the user is logged on or not, if appropriate.
4. Add a trigger that repeats every one minute.
5. Configure the action to start the project's virtual-environment Python executable.
6. Set the arguments to:

```text
.\coordinator\manage.py mark_stale_workers
```

7. Set the working directory to the TrustGrid project root.
8. Configure the task not to start a second instance if the previous invocation is still running.
9. Configure appropriate execution credentials and permissions for database access.
10. Review the task's last-run result and execution history.

Use absolute paths in the actual Task Scheduler action.

For example, the program is the full path to `.venv\Scripts\python.exe`, and the arguments contain the full path to `coordinator\manage.py` followed by `mark_stale_workers`.

Do not run overlapping recovery jobs.

For Linux deployments, use an equivalent cron, systemd timer, or external scheduler.

### 4.4 Recovery monitoring

Periodically verify:

- The scheduled command executes successfully.
- Database connectivity is available.
- Stale workers transition to offline.
- Expired task instances transition to expired.
- Eligible tasks are returned to scheduling.
- Repeated recovery executions do not create duplicate rewards or invalid task transitions.

Investigate repeated worker disconnects, unusually high expiry counts, or tasks that repeatedly exhaust their execution attempts.

## 5. Health checks and troubleshooting

### PostgreSQL

```powershell
docker exec trustgrid-postgres pg_isready -U trustgrid -d trustgrid
```

### Redis

```powershell
docker exec trustgrid-redis redis-cli ping
```

Expected Redis response:

```text
PONG
```

### Django

```powershell
python .\coordinator\manage.py check
```

### Test suite

```powershell
pytest -q
```

### Code quality

```powershell
ruff check .
ruff format --check .
```

### Common operational problems

**Database connection failure**

- Check Docker Desktop and PostgreSQL container health.
- Inspect database logs.
- Verify local environment configuration without exposing credentials.
- Confirm the configured database host and port.

**Redis connection failure**

- Check Redis container health.
- Inspect Redis logs.
- Verify the configured cache URL.

**Workers unexpectedly offline**

- Check heartbeat connectivity.
- Check worker process logs.
- Verify that worker clocks are synchronized.
- Review the configured stale threshold.

**Tasks repeatedly expire**

- Check worker availability and execution duration.
- Review lease duration and heartbeat behavior.
- Inspect task recovery output.
- Investigate database latency and lock contention.

**Unexpected task failures**

- Inspect task and TaskInstance states.
- Review validation records and worker execution logs.
- Check whether the task exhausted its configured attempts.

## 6. Production deployment requirements

Production settings provide security-oriented configuration, but production readiness also requires deployment infrastructure and operational controls.

Before public deployment, configure and verify:

- A production WSGI or ASGI application server.
- HTTPS termination through a trusted reverse proxy or load balancer.
- Correct trusted-proxy and forwarded-header configuration.
- A valid production secret key.
- Explicit allowed hosts.
- Secure database credentials and restricted database access.
- Redis authentication, network restrictions, and persistence appropriate to the deployment.
- Process supervision and automatic restart policies.
- A dedicated worker deployment and lifecycle management.
- Scheduled stale-worker recovery.
- Centralized logs and operational alerting.
- Resource limits and capacity planning.
- Backup retention, off-host storage, encryption, and tested restoration.
- Database migration and rollback procedures.
- Security patching and dependency maintenance.

Do not expose PostgreSQL or Redis directly to the public internet.

Do not enable HSTS preload or long-lived HSTS settings until HTTPS behavior and all relevant subdomains have been verified.

The default docker-compose.yml provides local development infrastructure. A separate production deployment baseline is provided in docker-compose.production.yml. Follow the Production Deployment Guide before deploying publicly. The production baseline still requires the operational controls listed above.

## 7. Security and access control

- Keep `.env` out of version control.
- Never include API keys, database passwords, or secret keys in logs or support reports.
- Restrict administrative endpoints to authorized administrators.
- Protect worker API keys and rotate compromised credentials.
- Keep golden-task reference data coordinator-only.
- Restrict access to database backups and fraud assessment data.
- Apply least-privilege access to deployment and maintenance accounts.

Treat worker-generated results as untrusted input.

## 8. Incident response

For suspected compromise, data corruption, or persistent service failure:

1. Record the time and observed symptoms.
2. Preserve relevant application and infrastructure logs.
3. Restrict compromised credentials or affected worker