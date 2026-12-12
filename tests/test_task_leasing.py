import pytest
from accounts.models import Owner
from accounts.services import create_worker
from jobs.models import Job, Task
from rest_framework.test import APIClient
from scheduler.models import TaskInstance


@pytest.fixture
def pending_job(tg_owner):
    job = Job.objects.create(
        owner=tg_owner,
        name="Leasing Test Job",
        task_count=2,
    )
    Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [2, 3]},
    )
    Task.objects.create(
        job=job,
        sequence=1,
        input_payload={"operation": "multiply", "values": [3, 4]},
    )
    return job


@pytest.mark.django_db
def test_worker_can_lease_task(tg_worker_client, pending_job):
    response = tg_worker_client.post("/api/worker/tasks/lease/")

    assert response.status_code == 200
    assert response.data["job_id"] == pending_job.id
    assert response.data["input"] == {
        "operation": "add",
        "values": [2, 3],
    }
    assert response.data["nonce"]

    task = Task.objects.get(pk=response.data["task_id"])
    instance = TaskInstance.objects.get(pk=response.data["instance_id"])

    assert task.status == Task.Status.ACTIVE
    assert task.attempt_count == 1
    assert instance.status == TaskInstance.Status.LEASED


@pytest.mark.django_db
def test_worker_cannot_lease_same_active_task_again(
    tg_worker_client,
    pending_job,
):
    first = tg_worker_client.post("/api/worker/tasks/lease/")
    second = tg_worker_client.post("/api/worker/tasks/lease/")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.data["task_id"] != second.data["task_id"]


@pytest.mark.django_db
def test_no_tasks_returns_no_content(tg_worker_client, tg_owner):
    response = tg_worker_client.post("/api/worker/tasks/lease/")

    assert response.status_code == 204
    assert TaskInstance.objects.count() == 0


@pytest.mark.django_db
def test_expired_lease_can_be_reassigned(
    tg_worker_client,
    pending_job,
    tg_worker,
):
    from datetime import timedelta

    from django.utils import timezone

    first = tg_worker_client.post("/api/worker/tasks/lease/")
    instance = TaskInstance.objects.get(pk=first.data["instance_id"])

    instance.lease_expires_at = timezone.now() - timedelta(seconds=1)
    instance.save(update_fields=["lease_expires_at"])

    # Use another worker to demonstrate reassignment.
    from accounts.services import create_worker

    _, other_key = create_worker(tg_worker[0].owner, "Second Worker")
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {other_key}")

    second = client.post("/api/worker/tasks/lease/")

    assert second.status_code == 200
    assert second.data["task_id"] == first.data["task_id"]
    assert second.data["instance_id"] != first.data["instance_id"]

    instance.refresh_from_db()
    assert instance.status == TaskInstance.Status.EXPIRED
    assert second.data["instance_id"] != instance.id

    task = Task.objects.get(pk=first.data["task_id"])
    assert task.attempt_count == 2


@pytest.mark.django_db
def test_task_can_be_leased_by_multiple_distinct_workers(
    tg_worker_client,
    pending_job,
    tg_worker,
):
    from rest_framework.test import APIClient

    # This job requires two independent worker executions per task.
    pending_job.replication_factor = 2
    pending_job.save(update_fields=["replication_factor"])

    owner = tg_worker[0].owner

    # Register two additional workers.
    _, second_key = create_worker(owner, "Second Replication Worker")
    _, third_key = create_worker(owner, "Third Replication Worker")

    second_client = APIClient()
    second_client.credentials(HTTP_AUTHORIZATION=f"Bearer {second_key}")

    third_client = APIClient()
    third_client.credentials(HTTP_AUTHORIZATION=f"Bearer {third_key}")

    # First worker claims the first task.
    first = tg_worker_client.post("/api/worker/tasks/lease/")

    # Second worker should be allowed to claim that same task.
    second = second_client.post("/api/worker/tasks/lease/")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.data["task_id"] == second.data["task_id"]

    # A third worker must not get a third copy of that task.
    third = third_client.post("/api/worker/tasks/lease/")

    assert third.status_code == 200
    assert third.data["task_id"] != first.data["task_id"]

    # Confirm that the first task has exactly two instances,
    # assigned to two different workers.
    instances = TaskInstance.objects.filter(task_id=first.data["task_id"])

    assert instances.count() == 2
    assert instances.values("worker_id").distinct().count() == 2


@pytest.mark.django_db
def test_worker_cannot_lease_another_owners_task(tg_owner, tg_worker_client):
    other_owner = Owner.objects.create(
        name="Another Organization",
        slug="another-organization",
    )

    other_job = Job.objects.create(
        owner=other_owner,
        name="Private Organization Job",
        task_count=1,
    )

    other_task = Task.objects.create(
        job=other_job,
        sequence=0,
        input_payload={"operation": "add", "values": [100, 200]},
    )

    response = tg_worker_client.post("/api/worker/tasks/lease/")

    assert response.status_code == 204

    other_task.refresh_from_db()
    assert other_task.status == Task.Status.PENDING
    assert other_task.attempt_count == 0

    assert not TaskInstance.objects.filter(task=other_task).exists()
