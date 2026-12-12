"""Run reproducible PostgreSQL-backed TrustGrid benchmarks."""

import argparse
import os
import statistics
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Lock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COORDINATOR_ROOT = PROJECT_ROOT / "coordinator"

if str(COORDINATOR_ROOT) not in sys.path:
    sys.path.insert(0, str(COORDINATOR_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from accounts.models import Owner, Worker  # noqa: E402
from accounts.services import create_worker  # noqa: E402
from django.db import close_old_connections  # noqa: E402
from jobs.services import create_job  # noqa: E402
from ledger.models import CreditTransaction  # noqa: E402
from reputation.models import ReputationEvent  # noqa: E402
from scheduler.models import TaskInstance  # noqa: E402
from scheduler.services import (  # noqa: E402
    lease_next_task,
    submit_task_result,
)
from validation.models import GoldenTaskAssignment  # noqa: E402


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


def run_concurrent_scheduler_benchmark(*, tasks_per_job, owner, workers):
    """Measure scheduler throughput with concurrent workers."""

    worker_count = len(workers)

    if worker_count < 1:
        raise ValueError("At least one worker is required.")

    job = create_job(
        owner=owner,
        name=f"Concurrent Scheduler Benchmark ({worker_count} workers)",
        metadata={"benchmark": True, "concurrent_workers": worker_count},
        task_payloads=[{"operation": "add", "values": [10, 20]} for _ in range(tasks_per_job)],
        replication_factor=1,
    )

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

                if instance.task.job_id != job.id:
                    raise RuntimeError("Concurrent scheduler leased a task from another job.")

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

    print(f"\nConcurrent scheduler benchmark: {worker_count} workers")
    print("-" * 55)
    print(f"Tasks:              {tasks_per_job}")
    print(f"Workers:            {worker_count}")
    print("Replication factor: 1")

    started = time.perf_counter()

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [executor.submit(execute_worker, worker.pk) for worker in workers]

        results = [future.result() for future in futures]

    elapsed = time.perf_counter() - started

    job.refresh_from_db()

    if completed != tasks_per_job:
        raise RuntimeError(f"Expected {tasks_per_job} completed tasks, got {completed}.")

    if job.status != job.Status.COMPLETE:
        raise RuntimeError(f"Concurrent benchmark job ended with status {job.status}.")

    valid_instances = TaskInstance.objects.filter(
        task__job=job,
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
    print(f"Wall-clock time:    {elapsed:.3f} seconds")
    print(f"Tasks per second:   {completed / elapsed:.2f}")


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

    from django.db import connection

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
        for worker_count in (1, 5, 10, 20):
            run_concurrent_scheduler_benchmark(
                tasks_per_job=args.tasks_per_job,
                owner=scheduler_owner,
                workers=load_workers[:worker_count],
            )

    finally:
        cleanup_benchmark_owner(job_owner)
        cleanup_benchmark_owner(scheduler_owner)
        print("\nBenchmark-owned data cleaned up.")


if __name__ == "__main__":
    main()
