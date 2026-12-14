from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from accounts.models import Worker
from django.db import close_old_connections
from jobs.models import Job, Task
from ledger.models import CreditTransaction
from ledger.services import get_worker_credit_balance
from reputation.models import ReputationEvent, WorkerReputation
from scheduler.models import TaskInstance
from scheduler.services import lease_next_task, submit_task_result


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


@pytest.mark.django_db
def test_disputed_replicas_can_be_retried_with_new_workers(
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    from accounts.services import create_worker
    from rest_framework.test import APIClient

    worker1, _ = tg_worker
    worker2, key2 = create_worker(tg_owner, "Disagreement Worker 2")
    worker3, key3 = create_worker(tg_owner, "Retry Worker 1")
    worker4, key4 = create_worker(tg_owner, "Retry Worker 2")

    def make_client(key):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")
        return client

    client2 = make_client(key2)
    client3 = make_client(key3)
    client4 = make_client(key4)

    job = Job.objects.create(
        owner=tg_owner,
        name="Disagreement Retry Job",
        task_count=1,
        replication_factor=2,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    # First two workers submit disagreeing results.
    first_lease = tg_worker_client.post("/api/worker/tasks/lease/")
    second_lease = client2.post("/api/worker/tasks/lease/")

    assert first_lease.status_code == 200
    assert second_lease.status_code == 200
    assert first_lease.data["task_id"] == task.id
    assert second_lease.data["task_id"] == task.id

    first_result = tg_worker_client.post(
        f"/api/worker/tasks/{first_lease.data['instance_id']}/submit/",
        {"nonce": first_lease.data["nonce"], "result": {"value": 30}},
        format="json",
    )
    second_result = client2.post(
        f"/api/worker/tasks/{second_lease.data['instance_id']}/submit/",
        {"nonce": second_lease.data["nonce"], "result": {"value": 50}},
        format="json",
    )

    assert first_result.status_code == 200
    assert second_result.status_code == 200

    task.refresh_from_db()
    assert task.status == Task.Status.PENDING
    assert task.attempt_count == 2

    # Fresh workers receive the retry leases.
    third_lease = client3.post("/api/worker/tasks/lease/")
    fourth_lease = client4.post("/api/worker/tasks/lease/")

    assert third_lease.status_code == 200
    assert fourth_lease.status_code == 200
    assert third_lease.data["task_id"] == task.id
    assert fourth_lease.data["task_id"] == task.id

    # The retry workers agree, so the task should complete.
    third_result = client3.post(
        f"/api/worker/tasks/{third_lease.data['instance_id']}/submit/",
        {"nonce": third_lease.data["nonce"], "result": {"value": 30}},
        format="json",
    )
    fourth_result = client4.post(
        f"/api/worker/tasks/{fourth_lease.data['instance_id']}/submit/",
        {"nonce": fourth_lease.data["nonce"], "result": {"value": 30}},
        format="json",
    )

    assert third_result.status_code == 200
    assert fourth_result.status_code == 200

    task.refresh_from_db()
    job.refresh_from_db()

    assert task.status == Task.Status.COMPLETE
    assert job.status == Job.Status.COMPLETE
    assert task.attempt_count == 4


@pytest.mark.django_db
def test_disputed_task_fails_when_max_attempts_are_exhausted(
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    from accounts.services import create_worker
    from django.conf import settings
    from rest_framework.test import APIClient

    worker1, _ = tg_worker
    worker2, key2 = create_worker(tg_owner, "Final Attempt Worker")

    client2 = APIClient()
    client2.credentials(HTTP_AUTHORIZATION=f"Bearer {key2}")

    job = Job.objects.create(
        owner=tg_owner,
        name="Exhausted Attempts Job",
        task_count=1,
        replication_factor=2,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    # Simulate earlier failed attempts while preserving two available
    # final leases.
    task.attempt_count = settings.TRUSTGRID_MAX_TASK_ATTEMPTS - 2
    task.save(update_fields=["attempt_count"])

    first = tg_worker_client.post("/api/worker/tasks/lease/")
    second = client2.post("/api/worker/tasks/lease/")

    assert first.status_code == 200
    assert second.status_code == 200

    first_result = tg_worker_client.post(
        f"/api/worker/tasks/{first.data['instance_id']}/submit/",
        {"nonce": first.data["nonce"], "result": {"value": 30}},
        format="json",
    )
    second_result = client2.post(
        f"/api/worker/tasks/{second.data['instance_id']}/submit/",
        {"nonce": second.data["nonce"], "result": {"value": 50}},
        format="json",
    )

    assert first_result.status_code == 200
    assert second_result.status_code == 200

    task.refresh_from_db()
    job.refresh_from_db()

    assert task.attempt_count == settings.TRUSTGRID_MAX_TASK_ATTEMPTS
    assert task.status == Task.Status.FAILED
    assert job.status == Job.Status.FAILED


@pytest.mark.django_db
@pytest.mark.parametrize(
    "result",
    [
        None,
        [],
        ["invalid"],
        "invalid",
        123,
        True,
    ],
)
def test_non_object_result_payload_is_rejected(
    tg_worker_client,
    leased_task,
    result,
):
    response = tg_worker_client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": result,
        },
        format="json",
    )

    assert response.status_code == 400

    instance = TaskInstance.objects.get(
        pk=leased_task["instance_id"],
    )

    assert instance.status == TaskInstance.Status.LEASED
    assert instance.result_payload is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"result": {"value": 30}},
        {"nonce": "valid-nonce"},
        {"nonce": None, "result": {"value": 30}},
    ],
)
def test_incomplete_or_invalid_submission_payload_is_rejected(
    tg_worker_client,
    leased_task,
    payload,
):
    response = tg_worker_client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        payload,
        format="json",
    )

    assert response.status_code == 400

    instance = TaskInstance.objects.get(
        pk=leased_task["instance_id"],
    )

    assert instance.status == TaskInstance.Status.LEASED
    assert instance.result_payload is None


@pytest.mark.django_db
def test_unauthenticated_client_cannot_lease_task(tg_owner):
    from rest_framework.test import APIClient

    job = Job.objects.create(
        owner=tg_owner,
        name="Unauthenticated Lease Test",
        task_count=1,
    )
    Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    response = APIClient().post("/api/worker/tasks/lease/")

    assert response.status_code == 401
    assert TaskInstance.objects.count() == 0


@pytest.mark.django_db
def test_unauthenticated_client_cannot_submit_result(leased_task):
    from rest_framework.test import APIClient

    response = APIClient().post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 30},
        },
        format="json",
    )

    assert response.status_code == 401

    instance = TaskInstance.objects.get(
        pk=leased_task["instance_id"],
    )

    assert instance.status == TaskInstance.Status.LEASED
    assert instance.result_payload is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "worker_status",
    [
        "offline",
        "suspended",
        "revoked",
    ],
)
def test_inactive_worker_status_cannot_lease_tasks(
    tg_worker,
    tg_owner,
    worker_status,
):
    from rest_framework.test import APIClient

    worker, raw_key = tg_worker
    worker.status = worker_status
    worker.save(update_fields=["status"])

    job = Job.objects.create(
        owner=tg_owner,
        name="Inactive Worker Test",
        task_count=1,
    )
    Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw_key}")

    response = client.post("/api/worker/tasks/lease/")

    assert response.status_code == 401
    assert TaskInstance.objects.count() == 0


@pytest.mark.django_db
def test_invalid_api_key_cannot_lease_tasks(tg_worker):
    from rest_framework.test import APIClient

    _, raw_key = tg_worker

    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {raw_key}wrong",
    )

    response = client.post("/api/worker/tasks/lease/")

    assert response.status_code == 401
    assert TaskInstance.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "worker_status",
    [
        "offline",
        "suspended",
        "revoked",
    ],
)
def test_inactive_worker_status_cannot_submit_results(
    tg_worker,
    leased_task,
    worker_status,
):
    from rest_framework.test import APIClient

    worker, _ = tg_worker
    worker.status = worker_status
    worker.save(update_fields=["status"])

    client = APIClient()
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {tg_worker[1]}",
    )

    response = client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 30},
        },
        format="json",
    )

    assert response.status_code == 401

    instance = TaskInstance.objects.get(
        pk=leased_task["instance_id"],
    )
    assert instance.status == TaskInstance.Status.LEASED
    assert instance.result_payload is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "failure_case",
    [
        "wrong_nonce",
        "malformed_result",
        "expired_lease",
        "unauthenticated",
        "wrong_worker",
    ],
)
def test_rejected_submission_never_awards_credits_or_reputation(
    failure_case,
    tg_owner,
    tg_worker,
    tg_worker_client,
    leased_task,
):
    from datetime import timedelta

    from accounts.services import create_worker
    from django.utils import timezone
    from rest_framework.test import APIClient

    worker, _ = tg_worker
    client = tg_worker_client
    nonce = leased_task["nonce"]
    result = {"value": 30}

    if failure_case == "wrong_nonce":
        nonce = "incorrect-nonce"

    elif failure_case == "malformed_result":
        result = ["not", "an", "object"]

    elif failure_case == "expired_lease":
        instance = TaskInstance.objects.get(
            pk=leased_task["instance_id"],
        )
        instance.lease_expires_at = timezone.now() - timedelta(seconds=1)
        instance.save(update_fields=["lease_expires_at"])

    elif failure_case == "unauthenticated":
        client = APIClient()

    elif failure_case == "wrong_worker":
        _, other_key = create_worker(tg_owner, "Unauthorized Submitter")
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {other_key}",
        )

    response = client.post(
        f"/api/worker/tasks/{leased_task['instance_id']}/submit/",
        {
            "nonce": nonce,
            "result": result,
        },
        format="json",
    )

    expected_status = {
        "wrong_nonce": 403,
        "malformed_result": 400,
        "expired_lease": 410,
        "unauthenticated": 401,
        "wrong_worker": 403,
    }

    assert response.status_code == expected_status[failure_case]

    assert not CreditTransaction.objects.filter(
        task=leased_task["task"],
    ).exists()

    assert not ReputationEvent.objects.filter(
        task_instance_id=leased_task["instance_id"],
    ).exists()

    assert get_worker_credit_balance(worker) == 0

    if WorkerReputation.objects.filter(worker=worker).exists():
        reputation = WorkerReputation.objects.get(worker=worker)
        assert reputation.accepted_tasks == 0
        assert reputation.rejected_tasks == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicate_submissions_are_processed_once(
    tg_worker,
    tg_worker_client,
    leased_task,
):
    worker, raw_key = tg_worker

    barrier = Barrier(2)

    url = f"/api/worker/tasks/{leased_task['instance_id']}/submit/"
    payload = {
        "nonce": leased_task["nonce"],
        "result": {"value": 30},
    }

    def submit():
        close_old_connections()

        try:
            from rest_framework.test import APIClient

            client = APIClient()
            client.credentials(
                HTTP_AUTHORIZATION=f"Bearer {raw_key}",
            )

            barrier.wait(timeout=15)

            response = client.post(
                url,
                payload,
                format="json",
            )

            return response.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(submit),
            executor.submit(submit),
        ]
        statuses = [future.result() for future in futures]

    assert sorted(statuses) == [200, 409]

    instance = TaskInstance.objects.get(
        pk=leased_task["instance_id"],
    )
    task = Task.objects.get(pk=leased_task["task"].id)

    assert instance.status == TaskInstance.Status.VALID
    assert instance.result_payload == {"value": 30}
    assert task.status == Task.Status.COMPLETE

    assert (
        CreditTransaction.objects.filter(
            task_instance=instance,
        ).count()
        == 1
    )

    assert (
        ReputationEvent.objects.filter(
            task_instance=instance,
        ).count()
        == 1
    )

    assert get_worker_credit_balance(worker) == 10

    reputation = WorkerReputation.objects.get(worker=worker)

    assert reputation.score == 101
    assert reputation.accepted_tasks == 1
    assert reputation.rejected_tasks == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_replicated_submissions_reach_quorum_once(
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    from accounts.services import create_worker
    from rest_framework.test import APIClient

    worker1, key1 = tg_worker
    worker2, key2 = create_worker(tg_owner, "Concurrent Replica Worker")

    client1 = APIClient()
    client1.credentials(HTTP_AUTHORIZATION=f"Bearer {key1}")

    client2 = APIClient()
    client2.credentials(HTTP_AUTHORIZATION=f"Bearer {key2}")

    job = Job.objects.create(
        owner=tg_owner,
        name="Concurrent Replicated Submission Job",
        task_count=1,
        replication_factor=2,
    )

    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    lease1 = client1.post("/api/worker/tasks/lease/")
    lease2 = client2.post("/api/worker/tasks/lease/")

    assert lease1.status_code == 200
    assert lease2.status_code == 200
    assert lease1.data["task_id"] == task.id
    assert lease2.data["task_id"] == task.id

    barrier = Barrier(2)

    def submit(client, lease):
        close_old_connections()

        try:
            from rest_framework.test import APIClient

            concurrent_client = APIClient()
            concurrent_client.credentials(
                HTTP_AUTHORIZATION=client._credentials.get(
                    "HTTP_AUTHORIZATION",
                    "",
                ),
            )

            barrier.wait(timeout=15)

            return concurrent_client.post(
                f"/api/worker/tasks/{lease['instance_id']}/submit/",
                {
                    "nonce": lease["nonce"],
                    "result": {"value": 30},
                },
                format="json",
            ).status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(submit, client1, lease1.data),
            executor.submit(submit, client2, lease2.data),
        ]
        statuses = [future.result() for future in futures]

    assert statuses == [200, 200]

    task.refresh_from_db()
    job.refresh_from_db()

    assert task.status == Task.Status.COMPLETE
    assert job.status == Job.Status.COMPLETE

    instances = TaskInstance.objects.filter(task=task)

    assert instances.count() == 2
    assert instances.filter(status=TaskInstance.Status.VALID).count() == 2

    assert CreditTransaction.objects.filter(task=task).count() == 2
    assert (
        ReputationEvent.objects.filter(
            task_instance__task=task,
        ).count()
        == 2
    )

    assert get_worker_credit_balance(worker1) == 10
    assert get_worker_credit_balance(worker2) == 10

    for worker in (worker1, worker2):
        reputation = WorkerReputation.objects.get(worker=worker)

        assert reputation.score == 101
        assert reputation.accepted_tasks == 1
        assert reputation.rejected_tasks == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "worker_status",
    [
        Worker.Status.OFFLINE,
        Worker.Status.SUSPENDED,
        Worker.Status.REVOKED,
    ],
)
def test_ineligible_worker_cannot_lease_directly(tg_worker, tg_owner, worker_status):
    worker, _ = tg_worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Ineligible Worker Lease Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 42},
    )

    Worker.objects.filter(pk=worker.pk).update(status=worker_status)

    assert lease_next_task(worker) is None

    task.refresh_from_db()
    assert task.status == Task.Status.PENDING
    assert task.attempt_count == 0
    assert task.instances.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "worker_status",
    [
        Worker.Status.OFFLINE,
        Worker.Status.SUSPENDED,
        Worker.Status.REVOKED,
    ],
)
def test_ineligible_worker_cannot_submit_directly(
    tg_worker,
    leased_task,
    worker_status,
):
    worker, _ = tg_worker

    Worker.objects.filter(pk=worker.pk).update(status=worker_status)

    instance, error = submit_task_result(
        worker=worker,
        instance_id=leased_task["instance_id"],
        nonce=leased_task["nonce"],
        result={"value": 30},
    )

    assert instance is None
    assert error == "worker_inactive"

    stored_instance = TaskInstance.objects.get(pk=leased_task["instance_id"])
    assert stored_instance.status == TaskInstance.Status.LEASED
    assert stored_instance.result_payload is None


@pytest.mark.django_db
def test_inactive_owner_cannot_lease_directly(tg_worker, tg_owner):
    worker, _ = tg_worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Inactive Owner Lease Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 42},
    )

    tg_owner.is_active = False
    tg_owner.save(update_fields=["is_active"])

    assert lease_next_task(worker) is None

    task.refresh_from_db()
    assert task.status == Task.Status.PENDING
    assert task.attempt_count == 0
    assert task.instances.count() == 0


@pytest.mark.django_db
def test_inactive_owner_cannot_submit_directly(tg_worker, leased_task, tg_owner):
    worker, _ = tg_worker

    tg_owner.is_active = False
    tg_owner.save(update_fields=["is_active"])

    instance, error = submit_task_result(
        worker=worker,
        instance_id=leased_task["instance_id"],
        nonce=leased_task["nonce"],
        result={"value": 30},
    )

    assert instance is None
    assert error == "worker_inactive"

    stored_instance = TaskInstance.objects.get(pk=leased_task["instance_id"])
    assert stored_instance.status == TaskInstance.Status.LEASED
    assert stored_instance.result_payload is None


@pytest.mark.django_db
def test_expired_late_result_cannot_modify_completed_task(
    tg_worker,
    tg_worker_client,
    leased_task,
):

    worker, _ = tg_worker
    instance = TaskInstance.objects.get(
        pk=leased_task["instance_id"],
    )
    task = Task.objects.get(pk=leased_task["task"].id)
    job = Job.objects.get(pk=leased_task["job"].id)

    # Complete the task through its normal submission path.
    response = tg_worker_client.post(
        f"/api/worker/tasks/{instance.id}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 30},
        },
        format="json",
    )
    assert response.status_code == 200

    # Simulate an old expired instance attempting another submission.
    # Preserve its terminal state and the already-decided task outcome.
    instance.refresh_from_db()
    task.refresh_from_db()
    job.refresh_from_db()

    original_result = instance.result_payload
    original_task_status = task.status
    original_job_status = job.status
    original_balance = get_worker_credit_balance(worker)

    assert original_task_status == Task.Status.COMPLETE
    assert original_job_status == Job.Status.COMPLETE

    # A completed instance cannot be submitted again.
    late_response = tg_worker_client.post(
        f"/api/worker/tasks/{instance.id}/submit/",
        {
            "nonce": leased_task["nonce"],
            "result": {"value": 999},
        },
        format="json",
    )

    assert late_response.status_code == 409

    instance.refresh_from_db()
    task.refresh_from_db()
    job.refresh_from_db()

    assert instance.status == TaskInstance.Status.VALID
    assert instance.result_payload == original_result
    assert task.status == original_task_status
    assert job.status == original_job_status
    assert get_worker_credit_balance(worker) == original_balance


@pytest.mark.django_db
def test_expired_replica_cannot_modify_completed_task(
    tg_owner,
    tg_worker,
    tg_worker_client,
):
    from datetime import timedelta

    from accounts.services import create_worker
    from django.utils import timezone
    from rest_framework.test import APIClient
    from validation.models import TaskValidation

    worker1, _ = tg_worker
    worker2, key2 = create_worker(tg_owner, "Late Result Worker 2")
    worker3, key3 = create_worker(tg_owner, "Late Result Worker 3")

    def make_client(key):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")
        return client

    client2 = make_client(key2)
    client3 = make_client(key3)

    job = Job.objects.create(
        owner=tg_owner,
        name="Late Replica Isolation Test",
        task_count=1,
        replication_factor=2,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    # Worker 1 receives the original lease.
    first_lease = tg_worker_client.post("/api/worker/tasks/lease/")

    assert first_lease.status_code == 200
    assert first_lease.data["task_id"] == task.id

    first_instance = TaskInstance.objects.get(
        pk=first_lease.data["instance_id"],
    )

    # Expire the original lease.
    first_instance.lease_expires_at = timezone.now() - timedelta(seconds=1)
    first_instance.save(update_fields=["lease_expires_at"])

    # The next lease request processes the expired instance.
    second_lease = client2.post("/api/worker/tasks/lease/")

    assert second_lease.status_code == 200
    assert second_lease.data["task_id"] == task.id

    first_instance.refresh_from_db()
    assert first_instance.status == TaskInstance.Status.EXPIRED

    # Worker 3 receives the second replication slot.
    third_lease = client3.post("/api/worker/tasks/lease/")

    assert third_lease.status_code == 200
    assert third_lease.data["task_id"] == task.id

    # Both replacement workers submit agreeing results.
    for client, lease in (
        (client2, second_lease.data),
        (client3, third_lease.data),
    ):
        response = client.post(
            f"/api/worker/tasks/{lease['instance_id']}/submit/",
            {
                "nonce": lease["nonce"],
                "result": {"value": 30},
            },
            format="json",
        )
        assert response.status_code == 200

    task.refresh_from_db()
    job.refresh_from_db()

    validation = TaskValidation.objects.get(task=task)

    assert task.status == Task.Status.COMPLETE
    assert job.status == Job.Status.COMPLETE
    assert validation.status == TaskValidation.Status.ACCEPTED
    assert validation.accepted_result == {"value": 30}

    original_task_status = task.status
    original_job_status = job.status
    original_terminal_count = job.terminal_task_count
    original_failed_count = job.failed_task_count

    original_credits = CreditTransaction.objects.filter(
        task=task,
    ).count()

    # The expired worker submits a late, conflicting result.
    late_response = tg_worker_client.post(
        f"/api/worker/tasks/{first_instance.id}/submit/",
        {
            "nonce": first_lease.data["nonce"],
            "result": {"value": 999},
        },
        format="json",
    )

    assert late_response.status_code == 410

    # The late result must not alter the accepted decision.
    first_instance.refresh_from_db()
    task.refresh_from_db()
    job.refresh_from_db()
    validation.refresh_from_db()

    assert first_instance.status == TaskInstance.Status.EXPIRED
    assert first_instance.result_payload is None

    assert task.status == original_task_status
    assert job.status == original_job_status
    assert job.terminal_task_count == original_terminal_count
    assert job.failed_task_count == original_failed_count

    assert validation.status == TaskValidation.Status.ACCEPTED
    assert validation.accepted_result == {"value": 30}

    assert CreditTransaction.objects.filter(task=task).count() == original_credits
    assert get_worker_credit_balance(worker1) == 0
