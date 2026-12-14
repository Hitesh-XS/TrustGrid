from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from accounts.services import create_worker
from django.db import close_old_connections, transaction
from django.utils import timezone
from jobs.models import Job, Task
from scheduler.services import (
    lease_next_task,
    recover_offline_worker_tasks,
    submit_task_result,
    transition_task_to_terminal,
)


@pytest.mark.django_db(transaction=True)
def test_two_workers_claim_different_tasks(tg_owner):
    job = Job.objects.create(
        owner=tg_owner,
        name="Concurrency Test Job",
        task_count=2,
    )

    Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 1},
    )
    Task.objects.create(
        job=job,
        sequence=1,
        input_payload={"value": 2},
    )

    worker_one, _ = create_worker(tg_owner, "Concurrent Worker One")
    worker_two, _ = create_worker(tg_owner, "Concurrent Worker Two")

    def claim(worker_id):
        close_old_connections()
        try:
            from accounts.models import Worker

            worker = Worker.objects.get(pk=worker_id)
            leased = lease_next_task(worker)
            return leased[0].task_id if leased else None
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(claim, worker_one.id),
            executor.submit(claim, worker_two.id),
        ]
        claimed_task_ids = [future.result() for future in futures]

    assert None not in claimed_task_ids
    assert len(set(claimed_task_ids)) == 2


@pytest.mark.django_db(transaction=True)
def test_multiple_workers_cannot_claim_same_single_replica_task(tg_owner):
    worker_count = 5

    job = Job.objects.create(
        owner=tg_owner,
        name="Single Task Competition Job",
        task_count=1,
        replication_factor=1,
    )

    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 100},
    )

    workers = [
        create_worker(tg_owner, f"Competition Worker {index}")[0] for index in range(worker_count)
    ]

    barrier = Barrier(worker_count)

    def claim(worker_id):
        close_old_connections()

        try:
            from accounts.models import Worker

            worker = Worker.objects.get(pk=worker_id)

            barrier.wait(timeout=10)

            leased = lease_next_task(worker)

            return leased[0].task_id if leased else None
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [executor.submit(claim, worker.id) for worker in workers]
        claimed_task_ids = [future.result() for future in futures]

    successful_claims = [task_id for task_id in claimed_task_ids if task_id is not None]

    assert successful_claims == [task.id]

    task.refresh_from_db()

    assert task.attempt_count == 1
    assert task.instances.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_recovery_expires_lease_only_once(tg_owner):
    from threading import Barrier

    from accounts.models import Worker
    from scheduler.models import TaskInstance

    job = Job.objects.create(
        owner=tg_owner,
        name="Concurrent Recovery Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 42},
    )

    worker, _ = create_worker(tg_owner, "Concurrent Recovery Worker")

    instance = lease_next_task(worker)[0]

    Worker.objects.filter(pk=worker.pk).update(
        status=Worker.Status.OFFLINE,
    )

    barrier = Barrier(2)

    def recover():
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return recover_offline_worker_tasks()
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(recover),
            executor.submit(recover),
        ]
        recovery_counts = [future.result() for future in futures]

    assert sorted(recovery_counts) == [0, 1]

    instance.refresh_from_db()
    task.refresh_from_db()

    assert instance.status == TaskInstance.Status.EXPIRED
    assert task.status == Task.Status.PENDING
    assert task.attempt_count == 1


@pytest.mark.django_db(transaction=True)
def test_worker_cannot_lease_task_while_recovery_is_settling(tg_owner, monkeypatch):
    import scheduler.services as scheduler_services
    from accounts.models import Worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Recovery And Leasing Race Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 42},
    )

    offline_worker, _ = create_worker(tg_owner, "Offline Recovery Worker")
    replacement_worker, _ = create_worker(tg_owner, "Replacement Worker")

    instance = lease_next_task(offline_worker)[0]

    Worker.objects.filter(pk=offline_worker.pk).update(
        status=Worker.Status.OFFLINE,
    )

    recovery_has_task_lock = Event()
    allow_recovery_to_finish = Event()

    original_settle = scheduler_services.settle_task_after_attempt_loss

    def paused_settle(task_to_settle, now):
        recovery_has_task_lock.set()

        if not allow_recovery_to_finish.wait(timeout=10):
            raise TimeoutError("Recovery was not released by the test.")

        return original_settle(task_to_settle, now)

    monkeypatch.setattr(
        scheduler_services,
        "settle_task_after_attempt_loss",
        paused_settle,
    )

    def recover():
        close_old_connections()
        try:
            return recover_offline_worker_tasks()
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as executor:
        recovery_future = executor.submit(recover)

        try:
            assert recovery_has_task_lock.wait(timeout=10), (
                "Recovery did not acquire the task lock."
            )

            # Recovery is holding the task lock at this point.
            leased = lease_next_task(replacement_worker)

            assert leased is None
        finally:
            allow_recovery_to_finish.set()

        assert recovery_future.result() == 1

    instance.refresh_from_db()
    task.refresh_from_db()

    assert instance.status == "expired"
    assert task.status == Task.Status.PENDING

    # Once recovery commits, the replacement worker can claim the task.
    replacement_lease = lease_next_task(replacement_worker)

    assert replacement_lease is not None
    assert replacement_lease[0].task_id == task.id

    task.refresh_from_db()
    assert task.attempt_count == 2


@pytest.mark.django_db(transaction=True)
def test_ten_workers_concurrently_claim_distinct_tasks(tg_owner):
    worker_count = 10
    task_count = 20

    job = Job.objects.create(
        owner=tg_owner,
        name="Concurrent Scheduler Load Job",
        task_count=task_count,
        replication_factor=1,
    )

    tasks = [
        Task.objects.create(
            job=job,
            sequence=index,
            input_payload={"value": index},
        )
        for index in range(task_count)
    ]

    workers = [
        create_worker(tg_owner, f"Load Test Worker {index}")[0] for index in range(worker_count)
    ]

    barrier = Barrier(worker_count)

    def claim(worker_id):
        close_old_connections()

        try:
            from accounts.models import Worker

            worker = Worker.objects.get(pk=worker_id)

            barrier.wait(timeout=15)

            leased = lease_next_task(worker)

            if leased is None:
                return None

            instance, _ = leased
            return instance.task_id, instance.id
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [executor.submit(claim, worker.id) for worker in workers]
        results = [future.result() for future in futures]

    successful_claims = [result for result in results if result is not None]

    claimed_task_ids = [task_id for task_id, _ in successful_claims]

    instance_ids = [instance_id for _, instance_id in successful_claims]

    assert len(successful_claims) == worker_count
    assert len(set(claimed_task_ids)) == worker_count
    assert len(set(instance_ids)) == worker_count

    for task in tasks:
        task.refresh_from_db()

        if task.id in claimed_task_ids:
            assert task.attempt_count == 1
            assert task.status == Task.Status.ACTIVE
        else:
            assert task.attempt_count == 0
            assert task.status == Task.Status.PENDING


@pytest.mark.django_db(transaction=True)
def test_concurrent_completion_of_final_tasks_completes_job(tg_owner, monkeypatch):
    import scheduler.services as scheduler_services
    from accounts.models import Worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Concurrent Final Task Completion Job",
        task_count=2,
        replication_factor=1,
    )

    Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 10},
    )
    Task.objects.create(
        job=job,
        sequence=1,
        input_payload={"value": 20},
    )

    worker_one, _ = create_worker(tg_owner, "Final Completion Worker One")
    worker_two, _ = create_worker(tg_owner, "Final Completion Worker Two")

    lease_one = lease_next_task(worker_one)
    lease_two = lease_next_task(worker_two)

    assert lease_one is not None
    assert lease_two is not None
    assert lease_one[0].task_id != lease_two[0].task_id

    completion_barrier = Barrier(2)
    original_transition = scheduler_services.transition_task_to_terminal

    def synchronized_transition(*, task, status, now):
        completion_barrier.wait(timeout=10)
        return original_transition(task=task, status=status, now=now)

    monkeypatch.setattr(
        scheduler_services,
        "transition_task_to_terminal",
        synchronized_transition,
    )

    def submit(worker_id, instance_id, nonce, result):
        close_old_connections()

        try:
            worker = Worker.objects.get(pk=worker_id)

            instance, error_code = submit_task_result(
                worker=worker,
                instance_id=instance_id,
                nonce=nonce,
                result=result,
            )

            return instance.status, error_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(
                submit,
                worker_one.pk,
                lease_one[0].pk,
                lease_one[1],
                {"value": 10},
            ),
            executor.submit(
                submit,
                worker_two.pk,
                lease_two[0].pk,
                lease_two[1],
                {"value": 20},
            ),
        ]

        results = [future.result(timeout=30) for future in futures]

    assert all(error_code is None for _, error_code in results)

    job.refresh_from_db()

    assert job.status == Job.Status.COMPLETE
    assert job.tasks.filter(status=Task.Status.COMPLETE).count() == 2


@pytest.mark.django_db(transaction=True)
def test_terminal_transition_updates_job_counters_once(tg_owner):
    job = Job.objects.create(
        owner=tg_owner,
        name="Terminal Counter Idempotency Job",
        task_count=2,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 1},
    )

    now = timezone.now()

    with transaction.atomic():
        locked_task = Task.objects.select_for_update().get(pk=task.pk)

        first_transition = transition_task_to_terminal(
            task=locked_task,
            status=Task.Status.COMPLETE,
            now=now,
        )
        second_transition = transition_task_to_terminal(
            task=locked_task,
            status=Task.Status.FAILED,
            now=now,
        )

    job.refresh_from_db()
    task.refresh_from_db()

    assert first_transition is True
    assert second_transition is False
    assert task.status == Task.Status.COMPLETE
    assert job.terminal_task_count == 1
    assert job.failed_task_count == 0
    assert job.status == Job.Status.PENDING


@pytest.mark.django_db(transaction=True)
def test_failed_terminal_transition_fails_job_and_updates_counters(tg_owner):
    job = Job.objects.create(
        owner=tg_owner,
        name="Terminal Failure Counter Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 1},
    )

    with transaction.atomic():
        locked_task = Task.objects.select_for_update().get(pk=task.pk)

        transitioned = transition_task_to_terminal(
            task=locked_task,
            status=Task.Status.FAILED,
            now=timezone.now(),
        )

    job.refresh_from_db()
    task.refresh_from_db()

    assert transitioned is True
    assert task.status == Task.Status.FAILED
    assert job.terminal_task_count == 1
    assert job.failed_task_count == 1
    assert job.status == Job.Status.FAILED


@pytest.mark.django_db(transaction=True)
def test_concurrent_terminal_transitions_update_job_counters_once(tg_owner):
    job = Job.objects.create(
        owner=tg_owner,
        name="Concurrent Terminal Counter Job",
        task_count=2,
    )

    tasks = [
        Task.objects.create(
            job=job,
            sequence=index,
            input_payload={"value": index},
        )
        for index in range(2)
    ]

    barrier = Barrier(2)

    def complete_task(task_id):
        close_old_connections()

        try:
            with transaction.atomic():
                task = Task.objects.select_for_update().get(pk=task_id)
                barrier.wait(timeout=10)

                return transition_task_to_terminal(
                    task=task,
                    status=Task.Status.COMPLETE,
                    now=timezone.now(),
                )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(complete_task, task.pk) for task in tasks]
        results = [future.result() for future in futures]

    job.refresh_from_db()

    assert results == [True, True]
    assert job.terminal_task_count == 2
    assert job.failed_task_count == 0
    assert job.status == Job.Status.COMPLETE


@pytest.mark.django_db(transaction=True)
def test_heartbeat_waits_for_offline_task_recovery(tg_owner, monkeypatch):
    import time

    import scheduler.services as scheduler_services
    from accounts.models import Worker
    from rest_framework.test import APIClient
    from scheduler.models import TaskInstance

    job = Job.objects.create(
        owner=tg_owner,
        name="Heartbeat Recovery Race Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 42},
    )

    worker, raw_key = create_worker(tg_owner, "Heartbeat Recovery Worker")
    instance = lease_next_task(worker)[0]

    Worker.objects.filter(pk=worker.pk).update(
        status=Worker.Status.OFFLINE,
    )

    recovery_has_task_lock = Event()
    allow_recovery_to_finish = Event()
    heartbeat_started = Event()

    original_settle = scheduler_services.settle_task_after_attempt_loss

    def paused_settle(task_to_settle, now):
        recovery_has_task_lock.set()

        if not allow_recovery_to_finish.wait(timeout=10):
            raise TimeoutError("Recovery was not released by the test.")

        return original_settle(task_to_settle, now)

    monkeypatch.setattr(
        scheduler_services,
        "settle_task_after_attempt_loss",
        paused_settle,
    )

    def recover():
        close_old_connections()
        try:
            return recover_offline_worker_tasks()
        finally:
            close_old_connections()

    def send_heartbeat():
        close_old_connections()
        try:
            client = APIClient()
            client.credentials(
                HTTP_AUTHORIZATION=f"Bearer {raw_key}",
            )
            heartbeat_started.set()
            response = client.post("/api/worker/heartbeat/")
            return response.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        recovery_future = executor.submit(recover)

        try:
            assert recovery_has_task_lock.wait(timeout=10), (
                "Recovery did not reach task settlement."
            )

            heartbeat_future = executor.submit(send_heartbeat)

            assert heartbeat_started.wait(timeout=10)

            # The recovery transaction still holds the worker row lock.
            time.sleep(0.2)
            assert not heartbeat_future.done(), "Heartbeat unexpectedly completed during recovery."
        finally:
            allow_recovery_to_finish.set()

        assert recovery_future.result() == 1
        assert heartbeat_future.result(timeout=10) == 200

    worker.refresh_from_db()
    instance.refresh_from_db()
    task.refresh_from_db()

    assert worker.status == Worker.Status.ACTIVE
    assert instance.status == TaskInstance.Status.EXPIRED
    assert task.status == Task.Status.PENDING
