import pytest
from jobs.models import Job, Task
from ledger.models import CreditTransaction
from ledger.services import get_worker_credit_balance
from reputation.models import WorkerReputation
from scheduler.models import TaskInstance


@pytest.fixture
def leased_task(tg_worker_client, tg_owner):
    job = Job.objects.create(
        owner=tg_owner,
        name="Result Test Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    response = tg_worker_client.post("/api/worker/tasks/lease/")
    assert response.status_code == 200

    return {
        "job": job,
        "task": task,
        "instance_id": response.data["instance_id"],
        "nonce": response.data["nonce"],
    }


@pytest.mark.django_db
def test_worker_can_submit_result(tg_worker_client, leased_task):
    response = tg_worker_client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 30},
        },
        format="json",
    )

    assert response.status_code == 200
    assert response.data["message"] == "Result accepted."

    instance = TaskInstance.objects.get(pk=leased_task["instance_id"])
    task = Task.objects.get(pk=leased_task["task"].id)
    job = Job.objects.get(pk=leased_task["job"].id)

    assert instance.status == TaskInstance.Status.VALID
    assert instance.result_payload == {"value": 30}
    assert task.status == Task.Status.COMPLETE
    assert job.status == Job.Status.COMPLETE


@pytest.mark.django_db
def test_wrong_nonce_is_rejected(tg_worker_client, leased_task):
    response = tg_worker_client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": "wrong-nonce",
            "result": {"value": 30},
        },
        format="json",
    )

    assert response.status_code == 403
    assert (
        TaskInstance.objects.get(pk=leased_task["instance_id"]).status == TaskInstance.Status.LEASED
    )


@pytest.mark.django_db
def test_duplicate_submission_is_rejected(tg_worker_client, leased_task):
    url = f"/api/worker/tasks/{leased_task['instance_id']}/submit/"
    payload = {
        "nonce": leased_task["nonce"],
        "result": {"value": 30},
    }

    first = tg_worker_client.post(url, payload, format="json")
    second = tg_worker_client.post(url, payload, format="json")

    assert first.status_code == 200
    assert second.status_code == 409


@pytest.mark.django_db
def test_another_worker_cannot_submit_result(tg_owner, leased_task):
    from accounts.services import create_worker
    from rest_framework.test import APIClient

    _, other_key = create_worker(tg_owner, "Unrelated Worker")
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {other_key}")

    response = client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 30},
        },
        format="json",
    )

    assert response.status_code == 403


@pytest.mark.django_db
def test_expired_result_is_rejected(tg_worker_client, leased_task):
    from datetime import timedelta

    from django.utils import timezone

    instance = TaskInstance.objects.get(pk=leased_task["instance_id"])
    instance.lease_expires_at = timezone.now() - timedelta(seconds=1)
    instance.save(update_fields=["lease_expires_at"])

    response = tg_worker_client.post(
        f"/api/worker/tasks/{instance.id}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 30},
        },
        format="json",
    )

    assert response.status_code == 410
    instance.refresh_from_db()
    assert instance.status == TaskInstance.Status.EXPIRED
    assert Task.objects.get(pk=leased_task["task"].id).status == Task.Status.PENDING


@pytest.mark.django_db
def test_successful_submission_automatically_awards_credits(
    tg_worker,
    tg_worker_client,
    leased_task,
):
    worker, _ = tg_worker

    response = tg_worker_client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 30},
        },
        format="json",
    )

    assert response.status_code == 200
    assert get_worker_credit_balance(worker) == 10

    entry = CreditTransaction.objects.get(
        task_id=leased_task["task"].id,
        worker=worker,
    )

    assert entry.amount == 10
    assert entry.task_instance_id == leased_task["instance_id"]
    reputation = WorkerReputation.objects.get(worker=worker)

    assert reputation.score == 101
    assert reputation.accepted_tasks == 1
    assert reputation.rejected_tasks == 0


@pytest.mark.django_db
def test_replicated_task_rewards_only_workers_in_accepted_quorum(
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    from accounts.services import create_worker
    from rest_framework.test import APIClient

    worker1, _ = tg_worker

    # Create two additional workers.
    worker2, key2 = create_worker(tg_owner, "Replication Worker 2")
    worker3, key3 = create_worker(tg_owner, "Replication Worker 3")

    client2 = APIClient()
    client2.credentials(HTTP_AUTHORIZATION=f"Bearer {key2}")

    client3 = APIClient()
    client3.credentials(HTTP_AUTHORIZATION=f"Bearer {key3}")

    # Create a job requiring three independent executions.
    job = Job.objects.create(
        owner=tg_owner,
        name="Replicated Reward Test",
        task_count=1,
        replication_factor=3,
    )

    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    # All three workers lease the same task.
    clients = [tg_worker_client, client2, client3]
    leases = []

    for client in clients:
        response = client.post("/api/worker/tasks/lease/")
        assert response.status_code == 200
        assert response.data["task_id"] == task.id
        leases.append(response.data)

    # Workers 1 and 3 agree. Worker 2 disagrees.
    results = [
        {"value": 30},
        {"value": 50},
        {"value": 30},
    ]

    for client, lease, result in zip(clients, leases, results, strict=True):
        response = client.post(
            f"/api/worker/tasks/{lease['instance_id']}/submit/",
            {
                "nonce": lease["nonce"],
                "result": result,
            },
            format="json",
        )
        assert response.status_code == 200

    # Refresh task and job.
    task.refresh_from_db()
    job.refresh_from_db()

    assert task.status == Task.Status.COMPLETE
    assert job.status == Job.Status.COMPLETE

    # Check execution statuses.
    instance1 = TaskInstance.objects.get(pk=leases[0]["instance_id"])
    instance2 = TaskInstance.objects.get(pk=leases[1]["instance_id"])
    instance3 = TaskInstance.objects.get(pk=leases[2]["instance_id"])

    assert instance1.status == TaskInstance.Status.VALID
    assert instance2.status == TaskInstance.Status.INVALID
    assert instance3.status == TaskInstance.Status.VALID

    # Only workers in the accepted quorum receive credits.
    assert get_worker_credit_balance(worker1) == 10
    assert get_worker_credit_balance(worker2) == 0
    assert get_worker_credit_balance(worker3) == 10

    assert CreditTransaction.objects.filter(task=task).count() == 2
    # Agreeing workers gain reputation.
    reputation1 = WorkerReputation.objects.get(worker=worker1)
    reputation3 = WorkerReputation.objects.get(worker=worker3)

    assert reputation1.score == 101
    assert reputation1.accepted_tasks == 1
    assert reputation1.rejected_tasks == 0

    assert reputation3.score == 101
    assert reputation3.accepted_tasks == 1
    assert reputation3.rejected_tasks == 0

    # The verified dissenting worker loses reputation.
    reputation2 = WorkerReputation.objects.get(worker=worker2)

    assert reputation2.score == 95
    assert reputation2.accepted_tasks == 0
    assert reputation2.rejected_tasks == 1
