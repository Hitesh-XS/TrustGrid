import httpx
import pytest
from accounts.models import Owner
from accounts.services import create_worker
from django.core.wsgi import get_wsgi_application
from jobs.models import Job, Task
from jobs.services import create_job
from reputation.models import ReputationEvent, WorkerReputation
from rest_framework.test import APIClient
from scheduler.models import TaskInstance
from validation.golden import assign_golden_task, register_golden_task
from validation.models import GoldenTaskAssignment

from worker.client import CoordinatorClient
from worker.config import WorkerConfig
from worker.executor import TaskExecutor
from worker.runner import WorkerRunner


@pytest.fixture
def integration_setup():
    owner = Owner.objects.create(
        name="Integration Test Owner",
        slug="integration-test-owner",
    )

    worker, api_key = create_worker(
        owner=owner,
        name="Integration Test Worker",
    )

    job = create_job(
        owner=owner,
        name="Integration Test Job",
        metadata={"source": "pytest"},
        task_payloads=[
            {
                "task_type": "math.add",
                "numbers": [10, 20, 30],
            }
        ],
    )

    return owner, worker, api_key, job


@pytest.mark.django_db(transaction=True)
def test_worker_completes_real_coordinator_workflow(integration_setup):
    owner, worker, api_key, job = integration_setup

    task = Task.objects.get(job=job, sequence=0)

    application = get_wsgi_application()

    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
        poll_interval_seconds=0.01,
        request_timeout_seconds=5,
    )

    with CoordinatorClient(
        config,
        transport=transport,
    ) as client:
        runner = WorkerRunner(
            client=client,
            executor=TaskExecutor(),
            poll_interval_seconds=config.poll_interval_seconds,
        )

        submitted = runner.run_once()

    assert submitted is True

    task.refresh_from_db()
    job.refresh_from_db()
    worker.refresh_from_db()

    instance = TaskInstance.objects.get(
        task=task,
        worker=worker,
    )

    assert instance.status == TaskInstance.Status.VALID

    assert instance.result_payload == {
        "result": 60,
    }

    assert instance.submitted_at is not None

    assert task.status == Task.Status.COMPLETE
    assert job.status == Job.Status.COMPLETE

    assert worker.last_seen_at is not None


@pytest.mark.django_db(transaction=True)
def test_worker_handles_empty_coordinator_queue(integration_setup):
    owner, worker, api_key, job = integration_setup

    # Complete the only pending task before the worker polls.
    Task.objects.filter(job=job).update(
        status=Task.Status.COMPLETE,
    )

    job.status = Job.Status.COMPLETE
    job.save(update_fields=["status"])

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(
        config,
        transport=transport,
    ) as client:
        runner = WorkerRunner(
            client=client,
            executor=TaskExecutor(),
            poll_interval_seconds=2,
        )

        submitted = runner.run_once()

    assert submitted is False

    assert not TaskInstance.objects.filter(
        worker=worker,
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_worker_heartbeat_updates_last_seen_at(integration_setup):
    owner, worker, api_key, job = integration_setup

    worker.last_seen_at = None
    worker.save(update_fields=["last_seen_at"])

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        result = client.heartbeat()

    worker.refresh_from_db()

    assert result["status"] == "ok"
    assert result["last_seen_at"] is not None
    assert worker.last_seen_at is not None


@pytest.mark.django_db(transaction=True)
def test_offline_worker_reactivates_through_heartbeat(integration_setup):
    owner, worker, api_key, job = integration_setup

    worker.status = worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        result = client.heartbeat()

    worker.refresh_from_db()

    assert result["status"] == "ok"
    assert worker.status == worker.Status.ACTIVE
    assert worker.last_seen_at is not None


@pytest.mark.django_db(transaction=True)
def test_offline_worker_cannot_lease_tasks(integration_setup):
    owner, worker, api_key, job = integration_setup

    worker.status = worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            client.lease_task()

    assert exc_info.value.response.status_code == 401

    worker.refresh_from_db()
    assert worker.status == worker.Status.OFFLINE

    task = Task.objects.get(job=job, sequence=0)
    assert not TaskInstance.objects.filter(task=task).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "worker_status",
    [
        "suspended",
        "revoked",
    ],
)
def test_suspended_or_revoked_worker_cannot_reactivate(
    integration_setup,
    worker_status,
):
    owner, worker, api_key, job = integration_setup

    worker.status = worker_status
    worker.save(update_fields=["status"])

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            client.heartbeat()

    assert exc_info.value.response.status_code == 401

    worker.refresh_from_db()
    assert worker.status == worker_status


@pytest.mark.django_db(transaction=True)
def test_assigned_worker_can_lease_golden_task_without_reference(
    integration_setup,
):
    owner, worker, api_key, job = integration_setup

    task = Task.objects.get(job=job, sequence=0)

    reference_result = {"result": 60}

    golden = register_golden_task(
        task=task,
        reference_result=reference_result,
    )

    assignment = assign_golden_task(
        golden_task=golden,
        worker=worker,
    )

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        lease = client.lease_task()

    assert lease is not None
    assert lease["input"] == {
        "task_type": "math.add",
        "numbers": [10, 20, 30],
    }

    assert "reference_result" not in lease
    assert "golden_reference" not in lease
    assert reference_result not in lease.values()

    assignment.refresh_from_db()

    assert assignment.status == GoldenTaskAssignment.Status.LEASED
    assert assignment.task_instance_id is not None

    task.refresh_from_db()
    assert task.golden_reference.reference_result == reference_result


@pytest.mark.django_db(transaction=True)
def test_unassigned_worker_cannot_lease_another_workers_golden_task(
    integration_setup,
):
    owner, assigned_worker, assigned_api_key, job = integration_setup

    task = Task.objects.get(job=job, sequence=0)

    golden = register_golden_task(
        task=task,
        reference_result={"result": 60},
    )

    assign_golden_task(
        golden_task=golden,
        worker=assigned_worker,
    )

    other_worker, other_api_key = create_worker(
        owner=owner,
        name="Unassigned Worker",
    )

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=other_api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        lease = client.lease_task()

    assert lease is None
    assert not TaskInstance.objects.filter(
        task=task,
        worker=other_worker,
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_unassigned_golden_task_cannot_be_leased(
    integration_setup,
):
    owner, worker, api_key, job = integration_setup

    task = Task.objects.get(job=job, sequence=0)

    register_golden_task(
        task=task,
        reference_result={"result": 60},
    )

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        lease = client.lease_task()

    assert lease is None
    assert not TaskInstance.objects.filter(task=task).exists()


@pytest.mark.django_db(transaction=True)
def test_ordinary_task_remains_leasable_without_golden_assignment(
    integration_setup,
):
    owner, worker, api_key, job = integration_setup

    task = Task.objects.get(job=job, sequence=0)

    application = get_wsgi_application()
    transport = httpx.WSGITransport(app=application)

    config = WorkerConfig(
        coordinator_url="http://testserver",
        api_key=api_key,
    )

    with CoordinatorClient(config, transport=transport) as client:
        lease = client.lease_task()

    assert lease is not None
    assert lease["input"] == task.input_payload

    assert TaskInstance.objects.filter(
        task=task,
        worker=worker,
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_incorrect_golden_result_preserves_other_active_replica(
    integration_setup,
):
    owner, worker, api_key, job = integration_setup

    job.replication_factor = 2
    job.save(update_fields=["replication_factor"])

    task = Task.objects.get(job=job, sequence=0)
    golden = register_golden_task(
        task=task,
        reference_result={"result": 60},
    )

    second_worker, second_api_key = create_worker(
        owner=owner,
        name="Second Golden Integration Worker",
    )

    first_assignment = assign_golden_task(
        golden_task=golden,
        worker=worker,
    )
    second_assignment = assign_golden_task(
        golden_task=golden,
        worker=second_worker,
    )

    first_client = APIClient()
    first_client.credentials(HTTP_AUTHORIZATION=f"Bearer {api_key}")

    first_lease_response = first_client.post("/api/worker/tasks/lease/")
    assert first_lease_response.status_code == 200
    first_lease = first_lease_response.data

    second_client = APIClient()
    second_client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {second_api_key}",
    )

    second_lease_response = second_client.post(
        "/api/worker/tasks/lease/",
    )

    assert second_lease_response.status_code == 200
    second_lease = second_lease_response.data
    assert second_lease["task_id"] == task.pk

    submit_response = first_client.post(
        f"/api/worker/tasks/{first_lease['instance_id']}/submit/",
        {
            "nonce": first_lease["nonce"],
            "result": {"result": 999},
        },
        format="json",
    )

    assert submit_response.status_code == 200

    first_instance = TaskInstance.objects.get(
        pk=first_lease["instance_id"],
    )
    task.refresh_from_db()
    first_assignment.refresh_from_db()

    assert first_instance.status == TaskInstance.Status.INVALID
    assert first_assignment.status == GoldenTaskAssignment.Status.COMPLETED
    assert task.status == Task.Status.ACTIVE

    second_assignment.refresh_from_db()
    task.refresh_from_db()

    assert second_assignment.status == GoldenTaskAssignment.Status.LEASED
    assert task.status == Task.Status.ACTIVE
    assert task.attempt_count == 2


@pytest.mark.django_db(transaction=True)
def test_incorrect_golden_result_requeues_when_no_replica_remains(
    integration_setup,
):
    owner, worker, api_key, job = integration_setup

    job.replication_factor = 2
    job.save(update_fields=["replication_factor"])

    task = Task.objects.get(job=job, sequence=0)
    golden = register_golden_task(
        task=task,
        reference_result={"result": 60},
    )
    assignment = assign_golden_task(
        golden_task=golden,
        worker=worker,
    )

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {api_key}")

    lease_response = client.post("/api/worker/tasks/lease/")
    assert lease_response.status_code == 200
    lease = lease_response.data

    submit_response = client.post(
        f"/api/worker/tasks/{lease['instance_id']}/submit/",
        {
            "nonce": lease["nonce"],
            "result": {"result": 999},
        },
        format="json",
    )

    assert submit_response.status_code == 200

    instance = TaskInstance.objects.get(pk=lease["instance_id"])
    task.refresh_from_db()
    assignment.refresh_from_db()

    assert instance.status == TaskInstance.Status.INVALID
    assert assignment.status == GoldenTaskAssignment.Status.COMPLETED
    assert task.status == Task.Status.PENDING
    assert task.attempt_count == 1


@pytest.mark.django_db(transaction=True)
def test_incorrect_golden_result_fails_task_when_attempts_exhausted(
    integration_setup,
    settings,
):
    owner, worker, api_key, job = integration_setup

    job.replication_factor = 2
    job.save(update_fields=["replication_factor"])

    settings.TRUSTGRID_MAX_TASK_ATTEMPTS = 1

    task = Task.objects.get(job=job, sequence=0)
    golden = register_golden_task(
        task=task,
        reference_result={"result": 60},
    )
    assignment = assign_golden_task(
        golden_task=golden,
        worker=worker,
    )

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {api_key}")

    lease_response = client.post("/api/worker/tasks/lease/")
    assert lease_response.status_code == 200
    lease = lease_response.data

    submit_response = client.post(
        f"/api/worker/tasks/{lease['instance_id']}/submit/",
        {
            "nonce": lease["nonce"],
            "result": {"result": 999},
        },
        format="json",
    )

    assert submit_response.status_code == 200

    instance = TaskInstance.objects.get(pk=lease["instance_id"])
    task.refresh_from_db()
    job.refresh_from_db()
    assignment.refresh_from_db()

    assert instance.status == TaskInstance.Status.INVALID
    assert assignment.status == GoldenTaskAssignment.Status.COMPLETED
    assert task.status == Task.Status.FAILED
    assert task.attempt_count == 1
    assert job.status == Job.Status.FAILED


@pytest.mark.django_db(transaction=True)
def test_golden_failure_is_penalized_once_when_other_replicas_reach_quorum(
    integration_setup,
):
    owner, golden_worker, golden_api_key, job = integration_setup

    job.replication_factor = 3
    job.save(update_fields=["replication_factor"])

    task = Task.objects.get(job=job, sequence=0)
    golden = register_golden_task(
        task=task,
        reference_result={"result": 60},
    )

    workers = [(golden_worker, golden_api_key)]

    for index in range(2):
        worker, api_key = create_worker(
            owner=owner,
            name=f"Quorum Worker {index + 1}",
        )
        workers.append((worker, api_key))

    assignments = [
        assign_golden_task(
            golden_task=golden,
            worker=worker,
        )
        for worker, _ in workers
    ]

    clients = []

    # Lease all replicas before submitting any result.
    for _worker, api_key in workers:
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {api_key}",
        )

        lease_response = client.post("/api/worker/tasks/lease/")
        assert lease_response.status_code == 200

        clients.append((client, lease_response.data))

    # The golden worker submits an incorrect result.
    golden_client, golden_lease = clients[0]

    golden_response = golden_client.post(
        f"/api/worker/tasks/{golden_lease['instance_id']}/submit/",
        {
            "nonce": golden_lease["nonce"],
            "result": {"result": 999},
        },
        format="json",
    )

    assert golden_response.status_code == 200

    golden_instance = TaskInstance.objects.get(
        pk=golden_lease["instance_id"],
    )
    golden_worker.refresh_from_db()

    assert golden_instance.status == TaskInstance.Status.INVALID
    assert golden_worker.reputation.score == 95
    assert golden_worker.reputation.rejected_tasks == 1
    assert golden_worker.reputation.accepted_tasks == 0

    # The other two workers submit matching correct results.
    for client, lease in clients[1:]:
        response = client.post(
            f"/api/worker/tasks/{lease['instance_id']}/submit/",
            {
                "nonce": lease["nonce"],
                "result": {"result": 60},
            },
            format="json",
        )

        assert response.status_code == 200

    task.refresh_from_db()
    job.refresh_from_db()

    assert task.status == Task.Status.COMPLETE
    assert job.status == Job.Status.COMPLETE

    instances = list(
        TaskInstance.objects.filter(task=task).order_by("id"),
    )

    assert len(instances) == 3
    assert instances[0].status == TaskInstance.Status.INVALID
    assert all(instance.status == TaskInstance.Status.VALID for instance in instances[1:])

    for worker, _ in workers[1:]:
        worker.refresh_from_db()

        reputation = WorkerReputation.objects.get(worker=worker)

        assert reputation.score == 101
        assert reputation.accepted_tasks == 1
        assert reputation.rejected_tasks == 0

    golden_reputation = WorkerReputation.objects.get(
        worker=golden_worker,
    )

    assert golden_reputation.score == 95
    assert golden_reputation.accepted_tasks == 0
    assert golden_reputation.rejected_tasks == 1

    events = ReputationEvent.objects.filter(
        task_instance__task=task,
    )

    assert events.count() == 3
    assert (
        events.filter(
            worker=golden_worker,
            outcome=ReputationEvent.Outcome.REJECTED,
            score_delta=-5,
        ).count()
        == 1
    )

    for worker, _ in workers[1:]:
        assert (
            events.filter(
                worker=worker,
                outcome=ReputationEvent.Outcome.ACCEPTED,
                score_delta=1,
            ).count()
            == 1
        )

    for assignment in assignments:
        assignment.refresh_from_db()
        assert assignment.status == GoldenTaskAssignment.Status.COMPLETED
