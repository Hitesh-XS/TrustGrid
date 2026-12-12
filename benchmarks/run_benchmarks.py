"""Run reproducible PostgreSQL-backed TrustGrid benchmarks."""

import argparse
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COORDINATOR_ROOT = PROJECT_ROOT / "coordinator"

if str(COORDINATOR_ROOT) not in sys.path:
    sys.path.insert(0, str(COORDINATOR_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from accounts.models import Owner  # noqa: E402
from jobs.services import create_job  # noqa: E402


def percentile(values, percentile_value):
    """Return a nearest-rank percentile."""
    ordered = sorted(values)
    index = max(0, int((percentile_value / 100) * len(ordered) + 0.999999) - 1)
    return ordered[min(index, len(ordered) - 1)]


def run_job_creation_benchmark(*, iterations, warmups, tasks_per_job):
    """Measure transactional job and bulk task creation."""

    benchmark_id = uuid.uuid4().hex[:12]
    owner = Owner.objects.create(
        name=f"TrustGrid Benchmark {benchmark_id}",
        slug=f"trustgrid-benchmark-{benchmark_id}",
    )

    task_payloads = [
        {
            "operation": "add",
            "values": [index, index + 1],
        }
        for index in range(tasks_per_job)
    ]

    timings = []

    try:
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
                raise RuntimeError(f"Expected {tasks_per_job} tasks, created {job.tasks.count()}.")

            if run_number >= warmups:
                timings.append(elapsed)

            print(
                f"Run {run_number + 1:>3}: "
                f"{elapsed * 1000:>10.2f} ms" + (" (warm-up)" if run_number < warmups else "")
            )

        total_time = sum(timings)
        total_tasks = iterations * tasks_per_job

        print("\nResults")
        print("-------")
        print(f"Median latency:    {statistics.median(timings) * 1000:.2f} ms")
        print(f"P95 latency:       {percentile(timings, 95) * 1000:.2f} ms")
        print(f"P99 latency:       {percentile(timings, 99) * 1000:.2f} ms")
        print(f"Minimum latency:   {min(timings) * 1000:.2f} ms")
        print(f"Maximum latency:   {max(timings) * 1000:.2f} ms")
        print(f"Jobs per second:   {iterations / total_time:.2f}")
        print(f"Tasks per second:  {total_tasks / total_time:.2f}")
        print(f"Total tasks:       {total_tasks}")

    finally:
        # Delete only this run's uniquely identified benchmark owner.
        owner.delete()
        print("\nBenchmark-owned data cleaned up.")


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

    run_job_creation_benchmark(
        iterations=args.iterations,
        warmups=args.warmups,
        tasks_per_job=args.tasks_per_job,
    )


if __name__ == "__main__":
    main()
