"""Run reproducible PostgreSQL-backed TrustGrid benchmarks."""

import argparse
import os
import re
import statistics
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event, Lock, Thread

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COORDINATOR_ROOT = PROJECT_ROOT / "coordinator"

if str(COORDINATOR_ROOT) not in sys.path:
    sys.path.insert(0, str(COORDINATOR_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()


from accounts.models import Owner, Worker  # noqa: E402
from accounts.services import create_worker  # noqa: E402
from django.db import close_old_connections, connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402
from jobs.models import Job  # noqa: E402
from jobs.services import create_job  # noqa: E402
from ledger.models import CreditTransaction  # noqa: E402
from reputation.models import ReputationEvent  # noqa: E402
from scheduler.models import TaskInstance  # noqa: E402
from scheduler.services import (  # noqa: E402
    lease_next_task,
    submit_task_result,
)
from validation.golden import assign_golden_task, register_golden_task  # noqa: E402
from validation.models import GoldenTaskAssignment, TaskValidation  # noqa: E402


def normalize_sql(sql):
    """Normalize SQL whitespace and literal values for fingerprinting."""
    sql = re.sub(
        r'(\bDECLARE\s+)"[^"]+"',
        r'\1"?"',
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(r"'(?:''|[^'])*'", "?", sql)
    sql = re.sub(
        r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.])",
        "?",
        sql,
    )
    return " ".join(sql.split())


def print_sql_summary(queries, title, limit=20):
    """Print SQL statements grouped by normalized query text."""
    grouped = {}

    for query in queries:
        sql = normalize_sql(query["sql"])
        duration = float(query["time"])

        if sql not in grouped:
            grouped[sql] = {
                "count": 0,
                "total_time": 0.0,
                "max_time": 0.0,
            }

        stats = grouped[sql]
        stats["count"] += 1
        stats["total_time"] += duration
        stats["max_time"] = max(stats["max_time"], duration)

    print(f"\n{title}")
    print("-" * len(title))

    ranked = sorted(
        grouped.items(),
        key=lambda item: item[1]["total_time"],
        reverse=True,
    )

    for index, (sql, stats) in enumerate(ranked[:limit], start=1):
        print(f"\n{index}. Calls: {stats['count']}")
        print(f"   Total SQL time: {stats['total_time'] * 1000:.2f} ms")
        print(f"   Average time:   {stats['total_time'] / stats['count'] * 1000:.2f} ms")
        print(f"   Maximum time:   {stats['max_time'] * 1000:.2f} ms")
        print(f"   SQL: {sql[:1200]}")


def percentile(values, percentile_value):
    """Return a nearest-rank percentile."""
    ordered = sorted(values)
    index = max(
        0,
        int((percentile_value / 100) * len(ordered) + 0.999999) - 1,
    )
    return ordered[min(index, len(ordered) - 1)]


def print_latency_results(title, timings, operations):
    """Print latency and throughput statistics."""
    total_time = sum(timings)

    print(f"\n{title}")
    print("-" * len(title))
    print(f"Operations:        {operations}")
    print(f"Median latency:    {statistics.median(timings) * 1000:.2f} ms")
    print(f"P95 latency:       {percentile(timings, 95) * 1000:.2f} ms")
    print(f"P99 latency:       {percentile(timings, 99) * 1000:.2f} ms")
    print(f"Minimum latency:   {min(timings) * 1000:.2f} ms")
    print(f"Maximum latency:   {max(timings) * 1000:.2f} ms")
    print(f"Operations/sec:    {operations / total_time:.2f}")


def run_job_creation_benchmark(*, iterations, warmups, tasks_per_job, owner):
    """Measure transactional job and bulk task creation."""
    task_payloads = [
        {"operation": "add", "values": [index, index + 1]} for index in range(tasks_per_job)
    ]

    timings = []

    print("\nJob creation benchmark")
    print("----------------------")
    print(f"Warm-up runs:       {warmups}")
    print(f"Measured runs:      {iterations}")
    print(f"Tasks per job:      {tasks_per_job}")

    for run_number in range(warmups + iterations):
        started = time.perf_counter()

        job = create_job(
            owner=owner,
            name=f"Benchmark Job {run_number + 1}",
            metadata={"benchmark": True},
            task_payloads=task_payloads,
            replication_factor=1,
        )

        elapsed = time.perf_counter() - started

        if job.tasks.count() != tasks_per_job:
            raise RuntimeError("Job creation produced an unexpected task count.")

        if run_number >= warmups:
            timings.append(elapsed)

        print(
            f"Run {run_number + 1:>3}: "
            f"{elapsed * 1000:>10.2f} ms" + (" (warm-up)" if run_number < warmups else "")
        )

    print_latency_results("Job creation results", timings, iterations)


def run_scheduler_benchmark(*, tasks_per_job, owner, worker):
    """Measure real task leasing and result submission services."""
    job = create_job(
        owner=owner,
        name="Scheduler Benchmark Job",
        metadata={"benchmark": True},
        task_payloads=[{"operation": "add", "values": [10, 20]} for _ in range(tasks_per_job)],
        replication_factor=1,
    )

    lease_timings = []
    submission_timings = []

    print("\nScheduler benchmark")
    print("-------------------")
    print(f"Tasks:              {tasks_per_job}")
    print("Replication factor: 1")

    for task_number in range(tasks_per_job):
        lease_started = time.perf_counter()
        lease = lease_next_task(worker)
        lease_elapsed = time.perf_counter() - lease_started

        if lease is None:
            raise RuntimeError(f"Could not lease benchmark task {task_number + 1}.")

        instance, nonce = lease

        if instance.task.job_id != job.id:
            raise RuntimeError("Scheduler leased a task from another job.")

        lease_timings.append(lease_elapsed)

        submission_started = time.perf_counter()

        submitted_instance, error_code = submit_task_result(
            worker=worker,
            instance_id=instance.pk,
            nonce=nonce,
            result={"value": 30},
        )

        submission_elapsed = time.perf_counter() - submission_started

        if error_code is not None:
            raise RuntimeError(f"Result submission failed: {error_code}.")

        if submitted_instance.status != TaskInstance.Status.VALID:
            raise RuntimeError(
                f"Unexpected submitted instance status: {submitted_instance.status}."
            )

        submission_timings.append(submission_elapsed)

        if (task_number + 1) % 25 == 0:
            print(f"Completed {task_number + 1}/{tasks_per_job} tasks")

    job.refresh_from_db()

    if job.status != job.Status.COMPLETE:
        raise RuntimeError(f"Benchmark job ended with status {job.status}.")

    if job.terminal_task_count != tasks_per_job:
        raise RuntimeError(
            f"Expected {tasks_per_job} terminal tasks, got {job.terminal_task_count}."
        )

    if job.failed_task_count != 0:
        raise RuntimeError(f"Expected zero failed tasks, got {job.failed_task_count}.")

    print_latency_results(
        "Task leasing results",
        lease_timings,
        tasks_per_job,
    )

    print_latency_results(
        "Result submission results",
        submission_timings,
        tasks_per_job,
    )

    total_time = sum(lease_timings) + sum(submission_timings)

    print("\nEnd-to-end service throughput")
    print("------------------------------")
    print(f"Completed tasks:    {tasks_per_job}")
    print(f"Total service time: {total_time:.3f} seconds")
    print(f"Tasks per second:   {tasks_per_job / total_time:.2f}")


def profile_task_lease(*, owner, worker):
    """Profile SQL queries across a batch of successful task leases."""
    batch_size = 20

    create_job(
        owner=owner,
        name="Lease Query Profile Job",
        metadata={"benchmark": True, "query_profile": True},
        task_payloads=[{"operation": "add", "values": [10, 20]} for _ in range(batch_size)],
        replication_factor=1,
    )

    leases = []

    connection.queries_log.clear()

    with CaptureQueriesContext(connection) as queries:
        for _ in range(batch_size):
            lease = lease_next_task(worker)

            if lease is None:
                raise RuntimeError("Query profiling lease failed.")

            leases.append(lease)

    candidate_queries = [
        query["sql"]
        for query in queries.captured_queries
        if query["sql"].lstrip().startswith("DECLARE")
        and "jobs_task" in query["sql"]
        and "validation_goldentask" in query["sql"]
        and "scheduler_taskinstance" in query["sql"]
    ]

    if not candidate_queries:
        raise RuntimeError("Candidate task SQL was not captured.")

    candidate_sql = candidate_queries[0].split(" CURSOR FOR ", 1)[1]

    with open(
        "benchmark-candidate-query.sql",
        "w",
        encoding="utf-8",
    ) as query_file:
        query_file.write(candidate_sql)
        query_file.write(";\n")

    print("\nSaved complete candidate query to benchmark-candidate-query.sql.")

    for instance, nonce in leases:
        submitted_instance, error_code = submit_task_result(
            worker=worker,
            instance_id=instance.id,
            nonce=nonce,
            result={"value": 30},
        )

        if error_code is not None:
            raise RuntimeError(f"Could not complete profiling task: {error_code}")

        if submitted_instance.status != TaskInstance.Status.VALID:
            raise RuntimeError("Profiling task was not validated.")

    durations = [float(query["time"]) for query in queries.captured_queries]

    print("\nTask leasing SQL profile")
    print("------------------------")
    print(f"Successful leases: {len(leases)}")
    print(f"Total SQL queries: {len(queries.captured_queries)}")
    print(f"Total SQL time:    {sum(durations) * 1000:.2f} ms")

    print_sql_summary(
        queries.captured_queries,
        "Task leasing SQL grouped summary",
    )

    slowest_queries = sorted(
        queries.captured_queries,
        key=lambda query: float(query["time"]),
        reverse=True,
    )[:35]

    print("\nTop 35 slowest SQL queries")
    print("--------------------------")

    for index, query in enumerate(slowest_queries, start=1):
        print(f"\n{index}. {float(query['time']) * 1000:.2f} ms")
        print(query["sql"][:2000])

    print("\nBatch profiling completed successfully.")


def profile_golden_task_lease(*, owner, worker):
    """Profile golden-task leasing and explain its candidate query."""
    batch_size = 20

    job = create_job(
        owner=owner,
        name="Golden Task Lease Profile Job",
        metadata={"benchmark": True, "query_profile": True, "golden": True},
        task_payloads=[
            {"task_type": "addition", "operation": "add", "values": [10, 20]}
            for _ in range(batch_size)
        ],
        replication_factor=1,
    )

    tasks = list(job.tasks.order_by("sequence"))

    for task in tasks:
        golden_task = register_golden_task(
            task=task,
            reference_result={"value": 30},
        )
        assign_golden_task(
            golden_task=golden_task,
            worker=worker,
        )

    connection.queries_log.clear()

    # Capture the first lease separately so EXPLAIN is excluded
    # from the SQL timing summary.
    with CaptureQueriesContext(connection) as first_queries:
        first_lease = lease_next_task(worker)

    if first_lease is None:
        raise RuntimeError("Golden task profiling lease failed.")

    leases = [first_lease]

    candidate_queries = [
        query["sql"]
        for query in first_queries.captured_queries
        if query["sql"].lstrip().startswith("DECLARE")
        and "jobs_task" in query["sql"]
        and "validation_goldentask" in query["sql"]
        and "validation_goldentaskassignment" in query["sql"]
    ]

    if not candidate_queries:
        raise RuntimeError("Golden candidate task SQL was not captured.")

    candidate_sql = candidate_queries[0].split(" CURSOR FOR ", 1)[1]

    with open(
        "benchmark-golden-candidate-query.sql",
        "w",
        encoding="utf-8",
    ) as query_file:
        query_file.write(candidate_sql)
        query_file.write(";\n")

    # The first task is now leased. The remaining 19 tasks still
    # have pending golden assignments and are eligible for selection.
    print("\nGolden candidate query execution plan")
    print("--------------------------------------")

    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, VERBOSE) " + candidate_sql)
        execution_plan = cursor.fetchall()

    for row in execution_plan:
        print(row[0])

    # Capture the remaining 19 successful leases.
    with CaptureQueriesContext(connection) as remaining_queries:
        for _ in range(batch_size - 1):
            lease = lease_next_task(worker)

            if lease is None:
                raise RuntimeError("Golden task profiling lease failed.")

            leases.append(lease)

    captured_queries = [
        *first_queries.captured_queries,
        *remaining_queries.captured_queries,
    ]

    # Complete and validate all 20 golden tasks.
    for instance, nonce in leases:
        submitted_instance, error_code = submit_task_result(
            worker=worker,
            instance_id=instance.id,
            nonce=nonce,
            result={"value": 30},
        )

        if error_code is not None:
            raise RuntimeError(f"Golden profiling submission failed: {error_code}")

        if submitted_instance.status != TaskInstance.Status.VALID:
            raise RuntimeError("Golden profiling task was not validated.")

    print("\nGolden-task leasing SQL profile")
    print("--------------------------------")
    print(f"Golden tasks registered: {len(tasks)}")

    assignment_count = GoldenTaskAssignment.objects.filter(
        golden_task__task__job=job,
    ).count()

    print(f"Golden assignments:      {assignment_count}")
    print(f"Successful leases:       {len(leases)}")
    print(f"Captured SQL queries:    {len(captured_queries)}")

    total_sql_time = sum(float(query["time"]) for query in captured_queries)
    print(f"Total SQL time:          {total_sql_time * 1000:.2f} ms")

    print_sql_summary(
        captured_queries,
        "Golden-task leasing SQL grouped summary",
    )

    print("\nSaved candidate SQL to benchmark-golden-candidate-query.sql.")


def profile_golden_task_scale(*, owner, worker):
    """Explain golden-task candidate selection with 1,000 assignments."""
    batch_size = 1000

    job = create_job(
        owner=owner,
        name="Golden Task Scale Profile Job",
        metadata={
            "benchmark": True,
            "query_profile": True,
            "golden": True,
            "scale": batch_size,
        },
        task_payloads=[
            {
                "task_type": "addition",
                "operation": "add",
                "values": [10, 20],
            }
            for _ in range(batch_size)
        ],
        replication_factor=1,
    )

    tasks = job.tasks.order_by("sequence").iterator(chunk_size=200)

    for task in tasks:
        golden_task = register_golden_task(
            task=task,
            reference_result={"value": 30},
        )
        assign_golden_task(
            golden_task=golden_task,
            worker=worker,
        )

    print("\nLarge golden-task candidate query execution plan")
    print("------------------------------------------------")

    # Lease one task so the plan measures the remaining eligible tasks.
    lease = lease_next_task(worker)

    if lease is None:
        raise RuntimeError("Could not lease a large golden profiling task.")

    candidate_queries = [
        query["sql"]
        for query in connection.queries
        if query["sql"].lstrip().startswith("DECLARE")
        and "jobs_task" in query["sql"]
        and "validation_goldentask" in query["sql"]
        and "validation_goldentaskassignment" in query["sql"]
    ]

    if not candidate_queries:
        raise RuntimeError("Large golden candidate task SQL was not captured.")

    candidate_sql = candidate_queries[-1].split(" CURSOR FOR ", 1)[1]

    with open(
        "benchmark-golden-scale-candidate-query.sql",
        "w",
        encoding="utf-8",
    ) as query_file:
        query_file.write(candidate_sql)
        query_file.write(";\n")

    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, VERBOSE) " + candidate_sql)
        execution_plan = cursor.fetchall()

    for row in execution_plan:
        print(row[0])

    instance, nonce = lease

    submitted_instance, error_code = submit_task_result(
        worker=worker,
        instance_id=instance.id,
        nonce=nonce,
        result={"value": 30},
    )

    if error_code is not None:
        raise RuntimeError(f"Large golden profiling submission failed: {error_code}")

    if submitted_instance.status != TaskInstance.Status.VALID:
        raise RuntimeError("Large golden profiling task was not validated.")

    GoldenTaskAssignment.objects.filter(
        golden_task__task__job=job,
        status=GoldenTaskAssignment.Status.PENDING,
    ).update(
        status=GoldenTaskAssignment.Status.EXPIRED,
    )

    assignment_count = GoldenTaskAssignment.objects.filter(
        golden_task__task__job=job,
    ).count()

    remaining_count = job.tasks.filter(
        status__in=["pending", "active"],
    ).count()

    print("\nLarge golden-task profile summary")
    print("---------------------------------")
    print(f"Golden tasks registered: {batch_size}")
    print(f"Golden assignments:      {assignment_count}")
    print(f"Remaining eligible tasks: {remaining_count}")
    print("Successful leases:       1")
    print("Validated submissions:   1")
    print("\nSaved candidate SQL to benchmark-golden-scale-candidate-query.sql.")


def profile_result_submission(*, owner, worker):
    """Profile SQL queries for one successful result submission."""
    create_job(
        owner=owner,
        name="Submission Query Profile Job",
        metadata={"benchmark": True, "query_profile": True},
        task_payloads=[{"operation": "add", "values": [10, 20]}],
        replication_factor=1,
    )

    lease = lease_next_task(worker)

    if lease is None:
        raise RuntimeError("Could not lease query profiling task.")

    instance, nonce = lease
    connection.queries_log.clear()

    with CaptureQueriesContext(connection) as queries:
        submitted_instance, error_code = submit_task_result(
            worker=worker,
            instance_id=instance.pk,
            nonce=nonce,
            result={"value": 30},
        )

    if error_code is not None:
        raise RuntimeError(f"Query profiling submission failed: {error_code}.")

    if submitted_instance.status != TaskInstance.Status.VALID:
        raise RuntimeError("Query profiling task was not validated.")

    durations = [float(query["time"]) for query in queries.captured_queries]

    print("\nResult submission SQL profile")
    print("-----------------------------")
    print(f"Total SQL queries: {len(queries)}")
    print(f"Total SQL time:    {sum(durations) * 1000:.2f} ms")

    slowest_queries = sorted(
        queries.captured_queries,
        key=lambda query: float(query["time"]),
        reverse=True,
    )[:35]

    print("\nTop 35 slowest SQL queries")
    print("--------------------------")

    for index, query in enumerate(slowest_queries, start=1):
        print(f"\n{index}. {float(query['time']) * 1000:.2f} ms")
        print(query["sql"][:1500])


def profile_replicated_submission(*, owner, worker):
    """Profile both submissions for a replication-factor-2 task."""
    second_worker, _ = create_worker(
        owner,
        "Replicated Profile Worker",
    )

    job = create_job(
        owner=owner,
        name="Replicated Submission Profile Job",
        metadata={"benchmark": True, "query_profile": True},
        task_payloads=[{"operation": "add", "values": [10, 20]}],
        replication_factor=2,
    )

    task = job.tasks.get()

    first_lease = lease_next_task(worker)
    second_lease = lease_next_task(second_worker)

    if first_lease is None or second_lease is None:
        raise RuntimeError("Could not lease both task replicas.")

    first_instance, first_nonce = first_lease
    second_instance, second_nonce = second_lease

    if first_instance.task_id != task.id or second_instance.task_id != task.id:
        raise RuntimeError("Workers did not lease the same task.")

    def capture_submission(label, instance, nonce, submitting_worker):
        connection.queries_log.clear()

        with CaptureQueriesContext(connection) as queries:
            submitted_instance, error_code = submit_task_result(
                worker=submitting_worker,
                instance_id=instance.pk,
                nonce=nonce,
                result={"value": 30},
            )

        if error_code is not None:
            raise RuntimeError(f"{label} failed: {error_code}")

        durations = [float(query["time"]) for query in queries.captured_queries]

        print(f"\n{label}")
        print("-" * len(label))
        print(f"Result status:    {submitted_instance.status}")
        print(f"Total SQL queries: {len(queries)}")
        print(f"Total SQL time:    {sum(durations) * 1000:.2f} ms")

        for index, query in enumerate(
            sorted(
                queries.captured_queries,
                key=lambda item: float(item["time"]),
                reverse=True,
            )[:15],
            start=1,
        ):
            print(f"\n{index}. {float(query['time']) * 1000:.2f} ms")
            print(query["sql"][:1500])

        return submitted_instance

    first_result = capture_submission(
        "Replicated submission 1 (quorum incomplete)",
        first_instance,
        first_nonce,
        worker,
    )

    if first_result.status != TaskInstance.Status.SUBMITTED:
        raise RuntimeError("First replica should remain SUBMITTED.")

    second_result = capture_submission(
        "Replicated submission 2 (quorum decision)",
        second_instance,
        second_nonce,
        second_worker,
    )

    second_result.refresh_from_db()

    if second_result.status != TaskInstance.Status.VALID:
        raise RuntimeError("Second replica did not reach VALID status.")

    task.refresh_from_db()

    if task.status != task.Status.COMPLETE:
        raise RuntimeError("Replicated profiling task did not complete.")

    validation = TaskValidation.objects.get(task=task)

    print("\nReplicated validation outcome")
    print("-----------------------------")
    print(f"Task status:          {task.status}")
    print(f"Validation status:    {validation.status}")
    print(f"Accepted result:      {validation.accepted_result}")
    print(f"Platform class:       {validation.platform_class}")
    print(f"Agreeing workers:     {validation.agreeing_worker_ids}")
    print(f"Dissenting workers:   {validation.dissenting_worker_ids}")
    has_golden_assignment = GoldenTaskAssignment.objects.filter(
        task_instance__in=[first_instance, second_instance],
    ).exists()
    print(f"Golden reference:     {has_golden_assignment}")

    print("\nReplicated submission profiling completed successfully.")


def monitor_database_activity(stop_event, metrics, interval=0.01):
    """Sample PostgreSQL activity and track distinct observed lock waits."""
    close_old_connections()
    observed_waits = {}
    with connection.cursor() as cursor:
        cursor.execute("SET statement_timeout = '1000ms'")

    try:
        while not stop_event.is_set():
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT
                            COUNT(*),
                            COUNT(*) FILTER (WHERE state = 'active'),
                            COUNT(*) FILTER (
                                WHERE wait_event_type = 'Lock'
                            )
                        FROM pg_stat_activity
                        WHERE datname = current_database()
                          AND pid != pg_backend_pid()
                        """
                    )

                    total, active, lock_waiting = cursor.fetchone()

                    cursor.execute(
                        """
                        SELECT
                            waiting.pid,
                            waiting.wait_event,
                            waiting.query,
                            blocker.pid,
                            blocker.query,
                            waiting.xact_start,
                            waiting.query_start,
                            blocker.xact_start,
                            blocker.query_start,
                            waiting_lock.locktype,
                            CASE
                                WHEN waiting_lock.relation IS NOT NULL
                                THEN waiting_lock.relation::regclass::text
                                ELSE NULL
                            END,
                            waiting_lock.mode,
                            waiting_lock.granted,
                            waiting_lock.transactionid,
                            blocker_lock.mode,
                            blocker_lock.granted,
                            blocker_lock.transactionid,
                            jsonb_build_array(
                                waiting_lock.database,
                                waiting_lock.relation,
                                waiting_lock.page,
                                waiting_lock.tuple,
                                waiting_lock.virtualxid,
                                waiting_lock.transactionid,
                                waiting_lock.classid,
                                waiting_lock.objid,
                                waiting_lock.objsubid
                            )::text
                        FROM pg_stat_activity AS waiting
                        CROSS JOIN LATERAL
                            unnest(pg_blocking_pids(waiting.pid))
                            AS blocked_by(pid)
                        LEFT JOIN pg_stat_activity AS blocker
                            ON blocker.pid = blocked_by.pid
                        JOIN pg_locks AS waiting_lock
                            ON waiting_lock.pid = waiting.pid
                           AND waiting_lock.granted = FALSE
                        LEFT JOIN LATERAL (
                            SELECT
                                candidate.mode,
                                candidate.granted,
                                candidate.transactionid
                            FROM pg_locks AS candidate
                            WHERE candidate.pid = blocker.pid
                              AND candidate.locktype = waiting_lock.locktype
                              AND candidate.database
                                  IS NOT DISTINCT FROM waiting_lock.database
                              AND candidate.relation
                                  IS NOT DISTINCT FROM waiting_lock.relation
                              AND candidate.page
                                  IS NOT DISTINCT FROM waiting_lock.page
                              AND candidate.tuple
                                  IS NOT DISTINCT FROM waiting_lock.tuple
                              AND candidate.virtualxid
                                  IS NOT DISTINCT FROM waiting_lock.virtualxid
                              AND candidate.transactionid
                                  IS NOT DISTINCT FROM waiting_lock.transactionid
                              AND candidate.classid
                                  IS NOT DISTINCT FROM waiting_lock.classid
                              AND candidate.objid
                                  IS NOT DISTINCT FROM waiting_lock.objid
                              AND candidate.objsubid
                                  IS NOT DISTINCT FROM waiting_lock.objsubid
                            LIMIT 1
                        ) AS blocker_lock ON TRUE
                        WHERE waiting.datname = current_database()
                          AND waiting.pid != pg_backend_pid()
                          AND waiting.wait_event_type = 'Lock'
                        """
                    )

                    lock_details = cursor.fetchall()

                now = time.monotonic()

                with metrics["lock"]:
                    metrics["samples"] += 1
                    metrics["max_connections"] = max(metrics["max_connections"], total)
                    metrics["max_active"] = max(metrics["max_active"], active)
                    metrics["max_lock_waiting"] = max(metrics["max_lock_waiting"], lock_waiting)

                    current_waits = set()

                    for detail in lock_details:
                        (
                            pid,
                            wait_event,
                            waiting_query,
                            blocker_pid,
                            blocker_query,
                            waiting_xact_start,
                            waiting_query_start,
                            blocker_xact_start,
                            blocker_query_start,
                            lock_type,
                            relation,
                            waiting_mode,
                            waiting_granted,
                            waiting_transactionid,
                            blocker_mode,
                            blocker_granted,
                            blocker_transactionid,
                            lock_identity,
                        ) = detail

                        wait_key = (
                            pid,
                            blocker_pid,
                            lock_type,
                            lock_identity,
                        )
                        current_waits.add(wait_key)

                        if wait_key not in observed_waits:
                            observed_waits[wait_key] = {
                                "started": now,
                                "last_seen": now,
                                "samples": 0,
                            }
                            metrics["lock_wait_episodes"] += 1

                        episode = observed_waits[wait_key]
                        episode["last_seen"] = now
                        episode["samples"] += 1

                        observed_duration = episode["last_seen"] - episode["started"]
                        observed_duration_ms = observed_duration * 1000

                        metrics["lock_observations"] += 1
                        metrics["max_observed_wait_ms"] = max(
                            metrics["max_observed_wait_ms"],
                            observed_duration_ms,
                        )

                        key = (
                            waiting_query[:300],
                            blocker_query[:300] if blocker_query else "",
                            lock_type,
                            relation,
                            waiting_mode,
                            blocker_mode,
                        )

                        summary = metrics["blocker_summary"]

                        if key not in summary:
                            summary[key] = {
                                "count": 0,
                                "samples": 0,
                                "max_observed_wait_ms": 0.0,
                            }

                        summary[key]["samples"] += 1
                        summary[key]["max_observed_wait_ms"] = max(
                            summary[key]["max_observed_wait_ms"],
                            observed_duration_ms,
                        )

                        if episode["samples"] == 1:
                            summary[key]["count"] += 1

                        if len(metrics["lock_details"]) < 30:
                            example = detail[:17]
                            if example not in metrics["lock_details"]:
                                metrics["lock_details"].append(example)

                    for wait_key in list(observed_waits):
                        if wait_key not in current_waits:
                            del observed_waits[wait_key]

            except Exception as exc:
                with metrics["lock"]:
                    metrics["errors"].append(str(exc))

            stop_event.wait(interval)

    finally:
        close_old_connections()


def run_concurrent_scheduler_benchmark(
    *,
    tasks_per_job,
    owner,
    workers,
    job_count=1,
):
    """Measure scheduler throughput across one or more concurrent jobs."""
    worker_count = len(workers)

    if worker_count < 1:
        raise ValueError("At least one worker is required.")

    if job_count < 1 or tasks_per_job < 1:
        raise ValueError("Job count and task count must be positive.")

    if tasks_per_job % job_count:
        raise ValueError("Total tasks must be evenly divisible by job count.")

    tasks_per_job_group = tasks_per_job // job_count

    jobs = [
        create_job(
            owner=owner,
            name=(
                f"Concurrent Scheduler Benchmark "
                f"({worker_count} workers, {job_count} jobs, group {index + 1})"
            ),
            metadata={
                "benchmark": True,
                "concurrent_workers": worker_count,
                "benchmark_job_count": job_count,
            },
            task_payloads=[
                {"operation": "add", "values": [10, 20]} for _ in range(tasks_per_job_group)
            ],
            replication_factor=1,
        )
        for index in range(job_count)
    ]

    job_ids = {job.id for job in jobs}

    barrier = Barrier(worker_count)
    completion_lock = Lock()
    completed = 0

    def execute_worker(worker_id):
        nonlocal completed

        close_old_connections()

        lease_timings = []
        submission_timings = []

        try:
            worker = Worker.objects.get(pk=worker_id)

            barrier.wait(timeout=30)
            deadline = time.monotonic() + 300

            while True:
                with completion_lock:
                    if completed >= tasks_per_job:
                        break

                if time.monotonic() > deadline:
                    raise RuntimeError(f"Worker {worker_id} timed out during benchmark.")

                lease_started = time.perf_counter()
                lease = lease_next_task(worker)
                lease_elapsed = time.perf_counter() - lease_started

                if lease is None:
                    time.sleep(0.005)
                    continue

                instance, nonce = lease

                if instance.task.job_id not in job_ids:
                    raise RuntimeError(
                        "Concurrent scheduler leased a task outside the benchmark jobs."
                    )

                lease_timings.append(lease_elapsed)

                submission_started = time.perf_counter()

                submitted_instance, error_code = submit_task_result(
                    worker=worker,
                    instance_id=instance.pk,
                    nonce=nonce,
                    result={"value": 30},
                )

                submission_elapsed = time.perf_counter() - submission_started

                if error_code is not None:
                    raise RuntimeError(f"Worker {worker_id} submission failed: {error_code}.")

                if submitted_instance.status != TaskInstance.Status.VALID:
                    raise RuntimeError(
                        f"Unexpected concurrent submission status: {submitted_instance.status}."
                    )

                submission_timings.append(submission_elapsed)

                with completion_lock:
                    completed += 1

            return {
                "lease_timings": lease_timings,
                "submission_timings": submission_timings,
            }

        finally:
            close_old_connections()

    print(f"\nConcurrent scheduler benchmark: {worker_count} workers, {job_count} jobs")
    print("-" * 65)
    print(f"Total tasks:        {tasks_per_job}")
    print(f"Tasks per job:      {tasks_per_job_group}")
    print(f"Workers:            {worker_count}")
    print("Replication factor: 1")

    monitor_stop = Event()
    monitor_metrics = {
        "lock": Lock(),
        "samples": 0,
        "max_connections": 0,
        "max_active": 0,
        "max_lock_waiting": 0,
        "lock_observations": 0,
        "lock_wait_episodes": 0,
        "max_observed_wait_ms": 0.0,
        "blocker_summary": {},
        "errors": [],
        "lock_details": [],
    }

    monitor_thread = Thread(
        target=monitor_database_activity,
        args=(monitor_stop, monitor_metrics, 0.01),
        daemon=True,
    )
    monitor_thread.start()

    started = time.perf_counter()

    try:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(execute_worker, worker.pk) for worker in workers]
            results = [future.result() for future in futures]

    finally:
        monitor_stop.set()
        monitor_thread.join(timeout=5)

    elapsed = time.perf_counter() - started

    for job in jobs:
        job.refresh_from_db()

        if job.status != Job.Status.COMPLETE:
            raise RuntimeError(f"Benchmark job {job.pk} ended with status {job.status}.")

        if job.terminal_task_count != tasks_per_job_group:
            raise RuntimeError(
                f"Job {job.pk}: expected {tasks_per_job_group} terminal tasks, "
                f"got {job.terminal_task_count}."
            )

        if job.failed_task_count != 0:
            raise RuntimeError(
                f"Job {job.pk}: expected zero failed tasks, got {job.failed_task_count}."
            )

    if completed != tasks_per_job:
        raise RuntimeError(f"Expected {tasks_per_job} completed tasks, got {completed}.")

    valid_instances = TaskInstance.objects.filter(
        task__job_id__in=job_ids,
        status=TaskInstance.Status.VALID,
    ).count()

    if valid_instances != tasks_per_job:
        raise RuntimeError(f"Expected {tasks_per_job} valid instances, got {valid_instances}.")

    lease_timings = [timing for result in results for timing in result["lease_timings"]]

    submission_timings = [timing for result in results for timing in result["submission_timings"]]

    print_latency_results(
        "Concurrent task leasing",
        lease_timings,
        len(lease_timings),
    )

    print_latency_results(
        "Concurrent result submission",
        submission_timings,
        len(submission_timings),
    )

    print("\nConcurrent throughput")
    print("---------------------")
    print(f"Completed tasks:    {completed}")
    print(f"Valid instances:    {valid_instances}")
    print(f"Completed jobs:     {len(jobs)}")
    print(f"Wall-clock time:    {elapsed:.3f} seconds")
    print(f"Tasks per second:   {completed / elapsed:.2f}")

    print("\nPostgreSQL activity during benchmark")
    print("------------------------------------")
    print(f"Monitoring samples:        {monitor_metrics['samples']}")
    print(f"Peak connections:          {monitor_metrics['max_connections']}")
    print(f"Peak active sessions:      {monitor_metrics['max_active']}")
    print(f"Peak lock-waiting sessions: {monitor_metrics['max_lock_waiting']}")
    print(f"Monitoring errors:         {len(monitor_metrics['errors'])}")

    if monitor_metrics["errors"]:
        print("\nMonitoring errors")
        print("-----------------")

        for error in monitor_metrics["errors"][:5]:
            print(error)

    print("\nLock contention summary")
    print("-----------------------")
    print(f"Unique observed wait episodes: {monitor_metrics['lock_wait_episodes']}")
    print(f"Total lock-wait observations:  {monitor_metrics['lock_observations']}")
    print(f"Longest observed wait:         {monitor_metrics['max_observed_wait_ms']:.2f} ms")

    blockers = sorted(
        monitor_metrics["blocker_summary"].items(),
        key=lambda item: item[1]["count"],
        reverse=True,
    )

    for index, (queries, stats) in enumerate(blockers[:15], start=1):
        (
            waiting_query,
            blocker_query,
            lock_type,
            relation,
            waiting_mode,
            blocker_mode,
        ) = queries

        print(f"\n{index}. Wait episodes: {stats['count']}")
        print(f"Repeated samples: {stats['samples']}")
        print(f"Longest observed wait: {stats['max_observed_wait_ms']:.2f} ms")
        print(f"Waiting query: {waiting_query[:2000]}")
        print(f"Blocking query: {(blocker_query or '')[:2000]}")
        print(f"Lock type: {lock_type}")
        print(f"Relation: {relation}")
        print(f"Waiting mode: {waiting_mode}")
        print(f"Blocking mode: {blocker_mode}")

    if monitor_metrics["lock_details"]:
        print("\nObserved lock-wait examples")
        print("----------------------------")

        for detail in monitor_metrics["lock_details"]:
            (
                pid,
                wait_event,
                waiting_query,
                blocker_pid,
                blocker_query,
                waiting_xact_start,
                waiting_query_start,
                blocker_xact_start,
                blocker_query_start,
                lock_type,
                relation,
                waiting_mode,
                waiting_granted,
                waiting_transactionid,
                blocker_mode,
                blocker_granted,
                blocker_transactionid,
            ) = detail

            print(f"\nWaiting PID: {pid}")
            print(f"Wait event: {wait_event}")
            print(f"Waiting query: {waiting_query[:4000]}")
            print(f"Waiting transaction started: {waiting_xact_start}")
            print(f"Waiting query started: {waiting_query_start}")
            print(f"Blocking transaction started: {blocker_xact_start}")
            print(f"Blocking query started: {blocker_query_start}")
            print(f"Blocking query: {(blocker_query or '')[:4000]}")
            print(f"Lock type: {lock_type}")
            print(f"Relation: {relation}")
            print(f"Waiting mode: {waiting_mode}")
            print(f"Waiting granted: {waiting_granted}")
            print(f"Waiting transaction ID: {waiting_transactionid}")
            print(f"Blocking mode: {blocker_mode}")
            print(f"Blocking granted: {blocker_granted}")
            print(f"Blocking transaction ID: {blocker_transactionid}")


def cleanup_benchmark_owner(owner):
    """Delete benchmark data while respecting protected foreign keys."""
    worker_ids = list(owner.workers.values_list("id", flat=True))

    if worker_ids:
        instance_ids = list(
            TaskInstance.objects.filter(worker_id__in=worker_ids).values_list(
                "id",
                flat=True,
            )
        )

        GoldenTaskAssignment.objects.filter(worker_id__in=worker_ids).delete()

        CreditTransaction.objects.filter(worker_id__in=worker_ids).delete()

        ReputationEvent.objects.filter(worker_id__in=worker_ids).delete()

        TaskInstance.objects.filter(id__in=instance_ids).delete()

        owner.workers.filter(id__in=worker_ids).delete()

    owner.delete()


def main():
    parser = argparse.ArgumentParser(
        description="TrustGrid performance benchmarks.",
    )
    parser.add_argument("--iterations", type=int, default=10)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--tasks-per-job", type=int, default=100)

    args = parser.parse_args()

    if args.iterations < 1:
        parser.error("--iterations must be at least 1.")

    if args.warmups < 0:
        parser.error("--warmups cannot be negative.")

    if args.tasks_per_job < 1:
        parser.error("--tasks-per-job must be at least 1.")

    print("TrustGrid benchmark environment")
    print("--------------------------------")
    print(f"Database vendor: {connection.vendor}")
    print(f"Database engine: {connection.settings_dict['ENGINE']}")
    print(f"Database host:   {connection.settings_dict['HOST']}")
    print(f"Database port:   {connection.settings_dict['PORT']}")

    if connection.vendor != "postgresql":
        raise RuntimeError("These benchmarks require PostgreSQL.")

    benchmark_id = uuid.uuid4().hex[:12]

    job_owner = Owner.objects.create(
        name=f"TrustGrid Job Benchmark {benchmark_id}",
        slug=f"tg-job-bench-{benchmark_id}",
    )

    scheduler_owner = Owner.objects.create(
        name=f"TrustGrid Scheduler Benchmark {benchmark_id}",
        slug=f"tg-scheduler-bench-{benchmark_id}",
    )

    try:
        worker, _ = create_worker(
            scheduler_owner,
            f"Benchmark Worker {benchmark_id}",
        )

        load_workers = []

        for index in range(20):
            load_worker, _ = create_worker(
                scheduler_owner,
                f"Load Benchmark Worker {index + 1} {benchmark_id}",
            )
            load_workers.append(load_worker)

        run_job_creation_benchmark(
            iterations=args.iterations,
            warmups=args.warmups,
            tasks_per_job=args.tasks_per_job,
            owner=job_owner,
        )

        run_scheduler_benchmark(
            tasks_per_job=args.tasks_per_job,
            owner=scheduler_owner,
            worker=worker,
        )

        profile_task_lease(
            owner=scheduler_owner,
            worker=worker,
        )

        profile_golden_task_lease(
            owner=scheduler_owner,
            worker=worker,
        )

        profile_golden_task_scale(
            owner=scheduler_owner,
            worker=worker,
        )

        profile_result_submission(
            owner=scheduler_owner,
            worker=worker,
        )

        profile_replicated_submission(
            owner=scheduler_owner,
            worker=worker,
        )

        for worker_count in (1, 5, 10, 20):
            run_concurrent_scheduler_benchmark(
                tasks_per_job=args.tasks_per_job,
                owner=scheduler_owner,
                workers=load_workers[:worker_count],
                job_count=1,
            )

            if worker_count == 20:
                run_concurrent_scheduler_benchmark(
                    tasks_per_job=args.tasks_per_job,
                    owner=scheduler_owner,
                    workers=load_workers[:worker_count],
                    job_count=10,
                )

    finally:
        cleanup_benchmark_owner(job_owner)
        cleanup_benchmark_owner(scheduler_owner)
        print("\nBenchmark-owned data cleaned up.")


if __name__ == "__main__":
    main()
