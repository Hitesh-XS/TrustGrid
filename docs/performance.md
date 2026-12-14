
# TrustGrid Performance and Benchmark Report

## 1. Purpose

This document records the performance measurements and profiling work performed on TrustGrid.

The primary goals are:

- Measure job creation overhead.
- Measure scheduler throughput.
- Evaluate concurrent worker execution.
- Observe PostgreSQL lock contention.
- Profile task leasing and result submission.
- Evaluate golden-task selection at scale.
- Identify database indexes that are useful for the current workload.

These measurements describe a development benchmark environment. They are not production capacity guarantees.

## 2. Benchmark environment

The benchmark suite uses:

- Python 3.12.
- Django 5.2.
- Django REST Framework.
- PostgreSQL 16.
- Docker Compose.
- The actual TrustGrid scheduler and service functions.

The benchmark runner is:

`benchmarks/run_benchmarks.py`

It initializes Django directly and requires PostgreSQL.

It creates temporary benchmark owners and workers and removes benchmark-owned data during cleanup.

Do not run performance benchmarks against a production database.

## 3. Running benchmarks

From the project root:

```powershell
python .\benchmarks\run_benchmarks.py
```

Available arguments:

| Argument | Default | Description |
|---|---:|---|
| `--iterations` | 10 | Job-creation benchmark iterations |
| `--warmups` | 2 | Warmup iterations |
| `--tasks-per-job` | 100 | Task count used by the benchmark workloads |

Example:

```powershell
python .\benchmarks\run_benchmarks.py --iterations 10 --warmups 2 --tasks-per-job 100
```

For a larger scheduler workload:

```powershell
python .\benchmarks\run_benchmarks.py --iterations 10 --warmups 2 --tasks-per-job 2000
```

The benchmark runner exercises:

- Job creation.
- Sequential scheduler execution.
- Task lease profiling.
- Golden-task lease profiling.
- Golden-task scale profiling.
- Result submission profiling.
- Replicated result submission.
- Concurrent scheduler execution.
- PostgreSQL lock observation.

Concurrent scheduler workloads include:

- 1 worker and 1 job.
- 5 workers and 1 job.
- 10 workers and 1 job.
- 20 workers and 1 job.
- 20 workers and 10 jobs.

## 4. Scheduler throughput results

The following measurements were recorded during the 2,000-task scheduler benchmark.

### 4.1 Single and concurrent worker results

| Workers | Jobs | Throughput |
|---:|---:|---:|
| 1 | 1 | 11.64 tasks/sec |
| 5 | 1 | 17.49 tasks/sec |
| 10 | 1 | 18.88 tasks/sec |
| 20 | 1 | 16.36 tasks/sec |
| 20 | 10 | 15.66 tasks/sec |

These are observed measurements from one benchmark environment.

### 4.2 Results after reducing redundant indexes

The TaskInstance model initially had standalone indexes on its task and worker foreign keys.

The following migration removed those redundant indexes:

`coordinator/scheduler/migrations/0003_alter_taskinstance_task_alter_taskinstance_worker.py`

The existing compound indexes already cover the relevant lookup prefixes:

- `(task_id, worker_id)`
- `(worker_id, status)`

The measured index reduction saved approximately 560 KB in the tested database.

Subsequent throughput measurements were:

| Workers | Jobs | Throughput |
|---:|---:|---:|
| 1 | 1 | 13.59 tasks/sec |
| 5 | 1 | 18.36 tasks/sec |
| 10 | 1 | 16.93 tasks/sec |
| 20 | 1 | 14.96 tasks/sec |
| 20 | 10 | 14.57 tasks/sec |

The measurements are noisy and do not establish a consistent throughput improvement from index removal.

The index reduction was retained because it reduced index footprint and maintenance overhead without showing a correctness regression.

## 5. Lock contention observations

The benchmark runner samples PostgreSQL activity and uses:

- `pg_stat_activity`
- `pg_blocking_pids`
- `pg_locks`

The monitor samples at approximately 10 ms intervals.

Observed lock metrics from the original 2,000-task benchmark:

| Workers | Jobs | Lock observations | Maximum observed wait |
|---:|---:|---:|---:|
| 1 | 1 | 0 | 0 ms |
| 5 | 1 | 632 | 63 ms |
| 10 | 1 | 1,963 | 157 ms |
| 20 | 1 | 5,087 | 578 ms |
| 20 | 10 | 5,152 | 500 ms |

These are approximate monitoring observations.

Important interpretation limits:

- A sample is not necessarily a unique lock wait.
- Multiple samples can represent one wait episode.
- The current query shown by `pg_stat_activity` is not necessarily the original blocking statement.
- A transaction ID wait does not, by itself, prove a collision on the same application row.
- Sampling may miss short waits.
- The observed maximum is not a formal database latency percentile.

The measurements indicate that concurrent scheduling introduces database contention, but the benchmark alone does not identify every contention event as a specific application-level bottleneck.

## 6. SQL profiling

The benchmark profiling work examined important scheduler operations.

Representative measurements:

| Operation | Calls | Total observed time | Approx. average |
|---|---:|---:|---:|
| Candidate task query | 20 | 62 ms | 3.10 ms |
| Transaction commit | 20 | 62 ms | 3.10 ms |
| Expiry scan | 20 | 31 ms | 1.55 ms |
| Task row lock | 20 | 31 ms | 1.55 ms |
| Golden assignment update | 20 | 31 ms | 1.55 ms |
| Task-instance insert | 20 | 16 ms | 0.80 ms |
| Task update | 20 | 16 ms | 0.80 ms |
| Worker liveness update | 20 | 16 ms | 0.80 ms |
| Aggregate query | 20 | 0 ms | Below displayed precision |
| Job activation | 1 | 0 ms | Below displayed precision |

The displayed values are coarse profiling measurements and may be affected by timer resolution, query capture overhead, caching, and database state.

They should not be interpreted as stable production latency estimates.

## 7. Golden-task scaling

A golden-task scale experiment used:

- 1,000 golden tasks.
- 1,000 existing golden-task assignments.
- 999 remaining eligible assignments.

The candidate selection query used PostgreSQL `EXPLAIN ANALYZE`.

Observed plan timing:

| Measurement | Time |
|---|---:|
| Planning time | 1.452 ms |
| Execution time | 5.428 ms |

The query plan did not justify adding another index for the tested workload.

Index decisions should be revisited only when a materially different workload or query plan demonstrates a need.

## 8. Expiry query profiling

The lease-expiration query uses the existing composite index:

`(status, lease_expires_at)`

The tested query completed in approximately 1.076 ms in the measured warm, small-database environment.

This supports retaining the existing index for the current expiration query.

It does not establish performance at arbitrary production scale.

## 9. Index design decisions

Index design should balance:

- Read performance.
- Write overhead.
- Index storage.
- Query selectivity.
- Existing compound-index prefixes.
- Actual query plans.

The TaskInstance index reduction removed standalone foreign-key indexes that were redundant for the tested access patterns.

No additional golden-task index was justified by the measured query plan.

No index should be added solely because a field appears frequently in application code.

## 10. Benchmark limitations

The measurements have several limitations:

1. They were collected in a development environment.
2. Hardware and storage characteristics affect throughput.
3. PostgreSQL cache state affects query timing.
4. Concurrent background activity can affect results.
5. The lock monitor uses periodic sampling.
6. A small number of benchmark runs cannot establish stable percentiles.
7. Throughput does not measure fairness between workers.
8. Throughput does not independently prove correctness or fault tolerance.

The benchmark runner verifies expected completion counts and valid execution outcomes, but additional production-like load testing remains necessary.

## 11. Performance conclusions

The benchmark work supports the following conclusions:

- The scheduler successfully processes concurrent worker workloads.
- Throughput increases from one worker to moderate concurrency in the tested environment.
- Throughput does not increase linearly with worker count.
- Higher concurrency introduces observable PostgreSQL lock contention.
- Splitting work across multiple jobs did not eliminate the measured contention.
- Removing redundant indexes reduced database index footprint.
- The current golden-task selection query did not justify another index at the tested scale.
- The existing lease-expiration index serves the tested expiry query.

The measurements do not justify claiming unlimited horizontal scalability.

## 12. Future performance work

Potential future work:

- Repeated benchmark runs with controlled hardware.
- Median and percentile latency reporting.
- Long-duration worker churn tests.
- Larger task and worker populations.
- Database connection-pool evaluation.
- PostgreSQL query-plan regression tracking.
- Metrics export for Prometheus.
- Production-like network latency and failure injection.
- Fairness and starvation measurements.

Performance optimization should continue to be driven by reproducible measurements rather than assumptions.


## 13. Archived benchmark reports

Raw Phase 7 benchmark output is preserved in:

`benchmarks/results/`

The archive contains four reports:

| Report | Workload | Purpose |
|---|---:|---|
| `phase7-golden-scale-verified.txt` | 2,000 tasks | Primary verified Phase 7 benchmark |
| `phase7-final-smoke.txt` | 200 tasks | Historical smoke benchmark |
| `phase7-golden-scale-smoke-v2.txt` | 200 tasks | Historical golden-scale smoke benchmark |
| `phase7-golden-scale-smoke.txt` | 200 tasks | Earlier historical smoke benchmark |

### 13.1 Primary verified report

Use `phase7-golden-scale-verified.txt` as the primary reference when reviewing Phase 7 benchmark results.

Its job-creation benchmark used three measured runs after warm-up:

| Metric | Result |
|---|---:|
| Warm-up runs | 1 |
| Measured runs | 3 |
| Tasks per job | 2,000 |
| Median job-creation time | 128.75 ms |
| P95 job-creation time | 130.71 ms |
| P99 job-creation time | 130.71 ms |
| Approximate job-creation throughput | 8.70 jobs/sec |

The report also records scheduler, leasing, golden-task selection, result-submission, and concurrent execution measurements at the 2,000-task workload.

Consult the raw report for individual benchmark sections and their exact measurements.

### 13.2 Historical smoke reports

The other three reports are retained as historical evidence of earlier 200-task smoke runs.

They are useful for tracing benchmark development and comparing recorded behavior, but should not be treated as statistically equivalent to the verified report.

### 13.3 Interpretation and reproducibility

Archived results describe the environment and workload at the time they were collected.

When comparing future runs:

- Keep the task count and benchmark parameters consistent.
- Record the Python, Django, PostgreSQL, and hardware environment.
- Compare equivalent benchmark sections.
- Prefer repeated measured runs over single-run smoke results.
- Do not interpret development measurements as production capacity guarantees.

The benchmark runner remains the source for reproducing measurements. The archived text reports are historical records and are not regenerated automatically.

### 13.4 Supporting profiling artifacts

The results directory also preserves two supporting artifacts:

- `candidate-query.sql`: A captured PostgreSQL candidate-task selection query from the development benchmark environment. It contains historical database identifiers and is intended for profiling reference, not direct execution against another environment.
- `historical-lock-summary.txt`: A historical summary of scheduler throughput and observed PostgreSQL lock waits. Its original detailed source report is not included in the current archive.

These files provide supplementary profiling context. They should not be treated as independently reproducible benchmark reports.