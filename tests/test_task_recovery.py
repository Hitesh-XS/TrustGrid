from datetime import timedelta

import pytest
from accounts.models import Worker
from accounts.services import create_worker
from django.test import override_settings
from django.utils import timezone
from jobs.models import Job, Task
from rest_framework.test import APIClient
from scheduler.models import TaskInstance
from scheduler.services import (
    lease_next_task,
    recover_offline_worker_tasks,
)


@pytest.fixture
def leased_task(tg_worker, tg_worker_client, tg_owner):
    worker, _ = tg_worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Recovery Test Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [2, 3]},
    )

    response = tg_worker_client.post("/api/worker/tasks/lease/")
    assert response.status_code == 200

    instance = TaskInstance.objects.get(pk=response.data["instance_id"])

    return {
        "worker": worker,
        "job": job,
        "task": task,
        "instance": instance,
        "nonce": response.data["nonce"],
    }


@pytest.mark.django_db
def test_offline_worker_lease_is_recovered(leased_task):
    worker = leased_task["worker"]
    task = leased_task["task"]
    instance = leased_task["instance"]

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    recovered = recover_offline_worker_tasks()

    instance.refresh_from_db()
    task.refresh_from_db()

    assert recovered == 1
    assert instance.status == TaskInstance.Status.EXPIRED
    assert task.status == Task.Status.PENDING


@pytest.mark.django_db
def test_online_worker_lease_is_not_recovered(leased_task):
    instance = leased_task["instance"]

    recovered = recover_offline_worker_tasks()

    instance.refresh_from_db()

    assert recovered == 0
    assert instance.status == TaskInstance.Status.LEASED


@pytest.mark.django_db
def test_offline_worker_old_nonce_cannot_submit_after_recovery(
    leased_task,
    tg_worker_client,
):
    worker = leased_task["worker"]
    instance = leased_task["instance"]

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    recover_offline_worker_tasks()

    response = tg_worker_client.post(
        f"/api/worker/tasks/{instance.id}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 5},
        },
        format="json",
    )

    assert response.status_code == 401


@pytest.mark.django_db
def test_recovered_task_can_be_claimed_by_another_worker(
    leased_task,
):
    worker = leased_task["worker"]
    task = leased_task["task"]
    old_instance = leased_task["instance"]

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    recover_offline_worker_tasks()

    _, other_key = create_worker(worker.owner, "Recovery Worker")

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {other_key}")

    response = client.post("/api/worker/tasks/lease/")

    assert response.status_code == 200
    assert response.data["task_id"] == task.id
    assert response.data["instance_id"] != old_instance.id

    old_instance.refresh_from_db()

    assert old_instance.status == TaskInstance.Status.EXPIRED


@pytest.mark.django_db
def test_recovery_preserves_task_with_another_active_replica(
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    first_worker, _ = tg_worker
    second_worker, second_key = create_worker(tg_owner, "Second Replica")

    job = Job.objects.create(
        owner=tg_owner,
        name="Replicated Recovery Job",
        task_count=1,
        replication_factor=2,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [2, 3]},
    )

    first = tg_worker_client.post("/api/worker/tasks/lease/")
    second_client = APIClient()
    second_client.credentials(HTTP_AUTHORIZATION=f"Bearer {second_key}")
    second = second_client.post("/api/worker/tasks/lease/")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.data["task_id"] == task.id
    assert second.data["task_id"] == task.id

    first_instance = TaskInstance.objects.get(pk=first.data["instance_id"])
    second_instance = TaskInstance.objects.get(pk=second.data["instance_id"])

    first_worker.status = Worker.Status.OFFLINE
    first_worker.save(update_fields=["status"])

    recovered = recover_offline_worker_tasks()

    first_instance.refresh_from_db()
    second_instance.refresh_from_db()
    task.refresh_from_db()

    assert recovered == 1
    assert first_instance.status == TaskInstance.Status.EXPIRED
    assert second_instance.status == TaskInstance.Status.LEASED
    assert task.status == Task.Status.ACTIVE


@pytest.mark.django_db
def test_recovery_uses_supplied_current_time(leased_task):
    worker = leased_task["worker"]
    instance = leased_task["instance"]

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    now = timezone.now() + timedelta(seconds=5)

    recovered = recover_offline_worker_tasks(now=now)

    instance.refresh_from_db()

    assert recovered == 1
    assert instance.status == TaskInstance.Status.EXPIRED


@pytest.mark.django_db
def test_recovered_lease_returns_gone_for_old_result(
    leased_task,
    tg_worker_client,
):
    worker = leased_task["worker"]
    instance = leased_task["instance"]

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    recover_offline_worker_tasks()

    # Simulate the worker becoming active again with the same API key.
    worker.status = Worker.Status.ACTIVE
    worker.save(update_fields=["status"])

    response = tg_worker_client.post(
        f"/api/worker/tasks/{instance.id}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 5},
        },
        format="json",
    )

    assert response.status_code == 410

    instance.refresh_from_db()
    assert instance.status == TaskInstance.Status.EXPIRED


@pytest.mark.django_db
def test_offline_recovery_fails_task_after_max_attempts(
    leased_task,
):
    from django.conf import settings

    worker = leased_task["worker"]
    task = leased_task["task"]
    instance = leased_task["instance"]
    job = leased_task["job"]

    task.attempt_count = settings.TRUSTGRID_MAX_TASK_ATTEMPTS
    task.save(update_fields=["attempt_count"])

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    recovered = recover_offline_worker_tasks()

    task.refresh_from_db()
    instance.refresh_from_db()
    job.refresh_from_db()

    assert recovered == 1
    assert instance.status == TaskInstance.Status.EXPIRED
    assert task.status == Task.Status.FAILED
    assert job.status == "failed"


@pytest.mark.django_db
def test_recovery_does_not_fail_task_while_another_replica_is_active(  # noqa: F811
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    from django.conf import settings

    first_worker, _ = tg_worker
    second_worker, second_key = create_worker(tg_owner, "Second Replica")

    job = Job.objects.create(
        owner=tg_owner,
        name="Retry Limit Replica Job",
        task_count=1,
        replication_factor=2,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [2, 3]},
    )

    first = tg_worker_client.post("/api/worker/tasks/lease/")

    second_client = APIClient()
    second_client.credentials(HTTP_AUTHORIZATION=f"Bearer {second_key}")
    second = second_client.post("/api/worker/tasks/lease/")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.data["task_id"] == task.id
    assert second.data["task_id"] == task.id

    task.attempt_count = settings.TRUSTGRID_MAX_TASK_ATTEMPTS
    task.save(update_fields=["attempt_count"])

    first_worker.status = Worker.Status.OFFLINE
    first_worker.save(update_fields=["status"])

    recovered = recover_offline_worker_tasks()

    task.refresh_from_db()
    job.refresh_from_db()

    assert recovered == 1
    assert task.status == Task.Status.ACTIVE
    assert job.status == Job.Status.ACTIVE


@pytest.mark.django_db
def test_repeated_recovery_is_idempotent(leased_task):
    worker = leased_task["worker"]
    task = leased_task["task"]
    instance = leased_task["instance"]

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    # First recovery expires the lease.
    first_recovery = recover_offline_worker_tasks()

    instance.refresh_from_db()
    task.refresh_from_db()

    assert first_recovery == 1
    assert instance.status == TaskInstance.Status.EXPIRED
    assert task.status == Task.Status.PENDING

    # Repeating recovery must not process the same lease again.
    second_recovery = recover_offline_worker_tasks()

    instance.refresh_from_db()
    task.refresh_from_db()

    assert second_recovery == 0
    assert instance.status == TaskInstance.Status.EXPIRED
    assert task.status == Task.Status.PENDING
    assert task.attempt_count == 1


@pytest.mark.django_db
def test_reconnected_worker_cannot_interfere_with_replacement_lease(
    leased_task,
    tg_worker_client,
):
    worker = leased_task["worker"]
    task = leased_task["task"]
    old_instance = leased_task["instance"]

    # Worker A goes offline and loses its lease.
    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    recovered = recover_offline_worker_tasks()

    assert recovered == 1

    # Worker B claims the recovered task.
    _, replacement_key = create_worker(worker.owner, "Replacement Worker")

    replacement_client = APIClient()
    replacement_client.credentials(HTTP_AUTHORIZATION=f"Bearer {replacement_key}")

    replacement = replacement_client.post("/api/worker/tasks/lease/")

    assert replacement.status_code == 200
    assert replacement.data["task_id"] == task.id

    replacement_instance = TaskInstance.objects.get(pk=replacement.data["instance_id"])

    # Worker A reconnects using its original credentials.
    heartbeat = tg_worker_client.post("/api/worker/heartbeat/")

    assert heartbeat.status_code == 200

    # Worker A attempts to submit its old result.
    old_result = tg_worker_client.post(
        f"/api/worker/tasks/{old_instance.id}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 5},
        },
        format="json",
    )

    assert old_result.status_code == 410

    old_instance.refresh_from_db()
    replacement_instance.refresh_from_db()
    task.refresh_from_db()

    assert old_instance.status == TaskInstance.Status.EXPIRED
    assert replacement_instance.status == TaskInstance.Status.LEASED
    assert task.status == Task.Status.ACTIVE


@pytest.mark.django_db
def test_recovery_preserves_task_when_another_replica_submitted(
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    first_worker, _ = tg_worker
    second_worker, second_key = create_worker(tg_owner, "Submitted Replica")

    job = Job.objects.create(
        owner=tg_owner,
        name="Submitted Replica Recovery Job",
        task_count=1,
        replication_factor=2,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [2, 3]},
    )

    first = tg_worker_client.post("/api/worker/tasks/lease/")

    second_client = APIClient()
    second_client.credentials(HTTP_AUTHORIZATION=f"Bearer {second_key}")
    second = second_client.post("/api/worker/tasks/lease/")

    assert first.status_code == 200
    assert second.status_code == 200

    second_result = second_client.post(
        f"/api/worker/tasks/{second.data['instance_id']}/submit/",
        {
            "nonce": second.data["nonce"],
            "result": {"value": 5},
        },
        format="json",
    )

    assert second_result.status_code == 200

    first_worker.status = Worker.Status.OFFLINE
    first_worker.save(update_fields=["status"])

    recovered = recover_offline_worker_tasks()

    first_instance = TaskInstance.objects.get(pk=first.data["instance_id"])
    second_instance = TaskInstance.objects.get(pk=second.data["instance_id"])

    task.refresh_from_db()

    assert recovered == 1
    assert first_instance.status == TaskInstance.Status.EXPIRED
    assert second_instance.status == TaskInstance.Status.SUBMITTED
    assert task.status == Task.Status.ACTIVE


@pytest.mark.django_db
@override_settings(TRUSTGRID_EXPIRY_BATCH_SIZE=2)
def test_scheduler_expires_only_one_bounded_batch(tg_owner):
    from accounts.services import create_worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Bounded Expiry Batch Job",
        task_count=3,
    )

    tasks = [
        Task.objects.create(
            job=job,
            sequence=index,
            input_payload={"value": index},
        )
        for index in range(3)
    ]

    worker, _ = create_worker(tg_owner, "Bounded Expiry Worker")

    original_instances = []

    for _ in range(3):
        leased = lease_next_task(worker)
        assert leased is not None
        original_instances.append(leased[0])

    expired_at = timezone.now() - timedelta(minutes=5)

    TaskInstance.objects.filter(
        pk__in=[instance.pk for instance in original_instances],
    ).update(lease_expires_at=expired_at)

    # A different worker can claim a task released by the expiry batch.
    replacement_worker, _ = create_worker(
        tg_owner,
        "Bounded Expiry Replacement Worker",
    )

    replacement = lease_next_task(replacement_worker)

    assert replacement is not None
    assert replacement[0].task_id == tasks[0].pk

    for instance in original_instances:
        instance.refresh_from_db()

    assert [instance.status for instance in original_instances].count(
        TaskInstance.Status.EXPIRED
    ) == 2

    assert original_instances[0].status == TaskInstance.Status.EXPIRED
    assert original_instances[1].status == TaskInstance.Status.EXPIRED
    assert original_instances[2].status == TaskInstance.Status.LEASED

    tasks[0].refresh_from_db()
    tasks[1].refresh_from_db()
    tasks[2].refresh_from_db()

    assert tasks[0].attempt_count == 2
    assert tasks[1].attempt_count == 1
    assert tasks[2].attempt_count == 1


@pytest.mark.django_db
def test_offline_recovery_processes_only_one_bounded_batch(
    tg_owner,
    tg_worker,
):
    from django.conf import settings

    worker, _ = tg_worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Bounded Offline Recovery Job",
        task_count=3,
    )

    tasks = [
        Task.objects.create(
            job=job,
            sequence=index,
            input_payload={"value": index},
        )
        for index in range(3)
    ]

    instances = [
        TaskInstance.objects.create(
            task=task,
            worker=worker,
            nonce_hash="a" * 64,
            lease_expires_at=timezone.now() + timedelta(minutes=5),
        )
        for task in tasks
    ]

    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    batch_size = min(2, settings.TRUSTGRID_EXPIRY_BATCH_SIZE)

    with override_settings(TRUSTGRID_EXPIRY_BATCH_SIZE=batch_size):
        recovered = recover_offline_worker_tasks()

    assert recovered == batch_size

    expired_count = TaskInstance.objects.filter(
        pk__in=[instance.pk for instance in instances],
        status=TaskInstance.Status.EXPIRED,
    ).count()

    leased_count = TaskInstance.objects.filter(
        pk__in=[instance.pk for instance in instances],
        status=TaskInstance.Status.LEASED,
    ).count()

    assert expired_count == batch_size
    assert leased_count == 3 - batch_size

    with override_settings(TRUSTGRID_EXPIRY_BATCH_SIZE=batch_size):
        recovered_again = recover_offline_worker_tasks()

    assert recovered_again == 3 - batch_size

    assert (
        TaskInstance.objects.filter(
            pk__in=[instance.pk for instance in instances],
            status=TaskInstance.Status.EXPIRED,
        ).count()
        == 3
    )
