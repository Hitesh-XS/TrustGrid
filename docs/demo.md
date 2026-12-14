# TrustGrid End-to-End Demonstration

## Overview

TrustGrid includes a management command that demonstrates a complete replicated task workflow using two locally created workers.

The demonstration exercises the coordinator, worker execution package, HTTP API, replicated result validation, credit ledger, reputation system, and fraud assessment pipeline.

## Prerequisites

Before running the demonstration:

- Activate the project's Python virtual environment.
- Ensure Docker Desktop is running.
- Ensure PostgreSQL and Redis services are healthy.
- Ensure the project `.env` file is configured.
- Apply database migrations.

Check the application:

```powershell
python .\coordinator\manage.py check
python .\coordinator\manage.py migrate
```

## Run the demonstration

From the TrustGrid project root:

```powershell
python .\coordinator\manage.py run_trustgrid_demo
```

The command creates a uniquely identified demo owner and two workers, then creates a job containing one replicated task.

Both workers execute the task through the worker runner and coordinator HTTP API. The command uses Django's in-process WSGI transport, so a separately running HTTP server is not required.

## Demonstration workflow

1. Creates an isolated demo owner.
2. Registers two workers under that owner.
3. Assigns both workers to the same platform class.
4. Creates a job with replication factor 2.
5. Executes the task independently through both workers.
6. Submits both results through the coordinator API.
7. Validates the replicated results and checks the accepted quorum.
8. Verifies that the task and job reach their completed states.
9. Persists worker fraud risk assessments.
10. Reports worker reputation, credit balances, and execution results.

The sample task adds four numbers:

```json
{
  "task_type": "math.add",
  "numbers": [10, 20, 30, 40]
}
```

Expected accepted result:

```json
{
  "result": 100
}
```

## Expected outcome

A successful run prints:

```text
TrustGrid demo completed successfully.
```

It then prints a JSON report containing:

- Demo identifier and owner ID.
- Job ID, status, task count, and replication factor.
- Task ID, status, input, and accepted result.
- Validation status, platform class, and agreeing worker IDs.
- Each worker's execution status, reputation, credit balance, and fraud assessment.

Expected terminal states:

| Component | Expected state |
|---|---|
| Job | COMPLETE |
| Task | COMPLETE |
| Validation | ACCEPTED |
| Worker execution 1 | VALID |
| Worker execution 2 | VALID |

Both workers should receive credit for the accepted task.

## Data persistence and safety

**This command writes persistent records to the configured database.**

Each execution creates a new demo owner, two workers, a job, a task, task instances, validation data, ledger entries, reputation records, and fraud assessments.

The command does not automatically delete these records after completion. This allows the resulting workflow to be inspected through the database and administrative interfaces.

The command does not intentionally modify existing jobs or workers. However:

- Run it against a development or dedicated demonstration database.
- Do not use a production database for demonstrations.
- Repeated executions create additional records.
- Keep the generated demo identifier from the JSON report when inspecting a particular run.
- Remove demonstration data only through an explicitly planned administrative cleanup process.

The worker API keys are generated internally and are not included in the JSON report.

## Automated test

The demonstration workflow is covered by an integration test:

```powershell
pytest .\tests\test_demo_command.py -q
```

The test verifies replicated execution, accepted validation, worker credits, reputation events, and fraud assessments.

## Related documentation

- [Architecture](architecture.md)
- [Invariants](invariants.md)
- [Threat model](threat-model.md)
- [Operations runbook](operations.md)
- [Performance benchmarks](performance.md)
- [Backup and recovery](backup-recovery.md)