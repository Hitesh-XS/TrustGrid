from datetime import timedelta

import pytest
from accounts.models import Worker
from accounts.services import create_worker
from django.db import IntegrityError
from django.utils import timezone
from jobs.models import Task
from jobs.services import create_job
from reputation.models import ReputationEvent, WorkerReputation
from reputation.services import record_golden_task_failure
from scheduler.models import TaskInstance
from validation.golden import assign_golden_task, register_golden_task
from validation.models import GoldenTask, GoldenTaskAssignment


@pytest.fixture
def golden_task(tg_owner):
    job = create_job(
        owner=tg_owner,
        name="Golden Task Test",
        metadata={},
        task_payloads=[
            {
                "task_type": "math.add",
                "numbers": [10, 20],
            }
        ],
    )
    return job.tasks.get(sequence=0)


@pytest.mark.django_db
def test_register_golden_task(golden_task):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    assert golden.task == golden_task
    assert golden.task_type == "math.add"
    assert golden.reference_result == {"result": 30}
    assert golden.is_active is True


@pytest.mark.django_db
def test_golden_reference_is_stored_separately_from_task_input(golden_task):
    original_input = golden_task.input_payload.copy()

    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    golden_task.refresh_from_db()

    assert golden_task.input_payload == original_input
    assert "reference_result" not in golden_task.input_payload
    assert golden.reference_result == {"result": 30}


@pytest.mark.django_db
def test_golden_task_type_is_normalized(golden_task):
    golden_task.input_payload["task_type"] = " MATH.ADD "
    golden_task.save(update_fields=["input_payload"])

    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    assert golden.task_type == "math.add"


@pytest.mark.django_db
def test_golden_task_rejects_non_dictionary_reference(golden_task):
    with pytest.raises(ValueError, match="dictionary"):
        register_golden_task(
            task=golden_task,
            reference_result=[30],
        )

    assert GoldenTask.objects.count() == 0


@pytest.mark.django_db
def test_golden_task_rejects_missing_task_type(golden_task):
    golden_task.input_payload = {"numbers": [10, 20]}
    golden_task.save(update_fields=["input_payload"])

    with pytest.raises(ValueError, match="task_type"):
        register_golden_task(
            task=golden_task,
            reference_result={"result": 30},
        )


@pytest.mark.django_db
def test_golden_task_rejects_non_finite_reference(golden_task):
    with pytest.raises(ValueError, match="valid JSON"):
        register_golden_task(
            task=golden_task,
            reference_result={"result": float("nan")},
        )


@pytest.mark.django_db
def test_golden_task_rejects_task_that_has_already_been_leased(golden_task):
    golden_task.attempt_count = 1
    golden_task.status = Task.Status.ACTIVE
    golden_task.save(update_fields=["attempt_count", "status"])

    with pytest.raises(ValueError, match="before leasing"):
        register_golden_task(
            task=golden_task,
            reference_result={"result": 30},
        )

    assert GoldenTask.objects.count() == 0


@pytest.mark.django_db
def test_golden_task_rejects_duplicate_registration(golden_task):
    register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    with pytest.raises(IntegrityError):
        register_golden_task(
            task=golden_task,
            reference_result={"result": 30},
        )

    assert GoldenTask.objects.count() == 1


@pytest.mark.django_db
def test_assign_golden_task(golden_task, tg_owner):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )
    worker, _ = create_worker(
        owner=tg_owner,
        name="Golden Test Worker",
    )

    assignment = assign_golden_task(
        golden_task=golden,
        worker=worker,
    )

    assert assignment.golden_task == golden
    assert assignment.worker == worker
    assert assignment.task_instance is None
    assert assignment.status == "pending"


@pytest.mark.django_db
def test_golden_task_cannot_be_assigned_twice_to_same_worker(
    golden_task,
    tg_owner,
):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )
    worker, _ = create_worker(
        owner=tg_owner,
        name="Golden Test Worker",
    )

    assign_golden_task(golden_task=golden, worker=worker)

    with pytest.raises(IntegrityError):
        assign_golden_task(golden_task=golden, worker=worker)

    assert golden.assignments.count() == 1


@pytest.mark.django_db
def test_inactive_golden_task_cannot_be_assigned(golden_task, tg_owner):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )
    golden.is_active = False
    golden.save(update_fields=["is_active"])

    worker, _ = create_worker(
        owner=tg_owner,
        name="Golden Test Worker",
    )

    with pytest.raises(ValueError, match="not active"):
        assign_golden_task(golden_task=golden, worker=worker)

    assert golden.assignments.count() == 0


@pytest.mark.django_db
def test_inactive_worker_cannot_receive_golden_assignment(
    golden_task,
    tg_owner,
):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )
    worker, _ = create_worker(
        owner=tg_owner,
        name="Offline Golden Worker",
    )
    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    with pytest.raises(ValueError, match="Worker must be active"):
        assign_golden_task(golden_task=golden, worker=worker)

    assert golden.assignments.count() == 0


@pytest.mark.django_db
def test_already_leased_task_cannot_be_assigned_as_golden(
    golden_task,
    tg_owner,
):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )
    golden_task.status = Task.Status.ACTIVE
    golden_task.attempt_count = 1
    golden_task.save(update_fields=["status", "attempt_count"])

    worker, _ = create_worker(
        owner=tg_owner,
        name="Golden Test Worker",
    )

    with pytest.raises(ValueError, match="must not have been leased"):
        assign_golden_task(golden_task=golden, worker=worker)

    assert golden.assignments.count() == 0


@pytest.mark.django_db
def test_expired_golden_assignment_can_be_reassigned_to_another_worker(
    golden_task,
    tg_owner,
):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    first_worker, _ = create_worker(
        owner=tg_owner,
        name="First Golden Worker",
    )
    second_worker, _ = create_worker(
        owner=tg_owner,
        name="Replacement Golden Worker",
    )

    first_assignment = assign_golden_task(
        golden_task=golden,
        worker=first_worker,
    )

    first_assignment.status = GoldenTaskAssignment.Status.EXPIRED
    first_assignment.save(update_fields=["status", "updated_at"])

    golden_task.attempt_count = 1
    golden_task.save(update_fields=["attempt_count"])

    replacement = assign_golden_task(
        golden_task=golden,
        worker=second_worker,
    )

    assert replacement.worker == second_worker
    assert replacement.status == GoldenTaskAssignment.Status.PENDING
    assert golden.assignments.count() == 2


@pytest.mark.django_db
def test_golden_task_cannot_be_reassigned_when_attempts_are_exhausted(
    golden_task,
    tg_owner,
    settings,
):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    worker, _ = create_worker(
        owner=tg_owner,
        name="Replacement Golden Worker",
    )

    golden_task.attempt_count = settings.TRUSTGRID_MAX_TASK_ATTEMPTS
    golden_task.save(update_fields=["attempt_count"])

    with pytest.raises(ValueError, match="maximum attempts"):
        assign_golden_task(
            golden_task=golden,
            worker=worker,
        )

    assert golden.assignments.count() == 0


@pytest.mark.django_db
def test_active_lease_blocks_golden_task_reassignment(golden_task, tg_owner):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    first_worker, _ = create_worker(
        owner=tg_owner,
        name="First Golden Worker",
    )
    second_worker, _ = create_worker(
        owner=tg_owner,
        name="Second Golden Worker",
    )

    assignment = assign_golden_task(
        golden_task=golden,
        worker=first_worker,
    )

    instance = TaskInstance.objects.create(
        task=golden_task,
        worker=first_worker,
        status=TaskInstance.Status.LEASED,
        nonce_hash="test-active-lease",
        lease_expires_at=timezone.now() + timedelta(minutes=1),
    )

    assignment.task_instance = instance
    assignment.status = GoldenTaskAssignment.Status.EXPIRED
    assignment.save(update_fields=["task_instance", "status", "updated_at"])

    golden_task.status = Task.Status.ACTIVE
    golden_task.attempt_count = 1
    golden_task.save(update_fields=["status", "attempt_count"])

    with pytest.raises(ValueError, match="replication slots"):
        assign_golden_task(
            golden_task=golden,
            worker=second_worker,
        )

    assert golden.assignments.count() == 1


@pytest.mark.django_db
def test_submitted_result_blocks_golden_task_reassignment(
    golden_task,
    tg_owner,
):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    first_worker, _ = create_worker(
        owner=tg_owner,
        name="First Golden Worker",
    )
    second_worker, _ = create_worker(
        owner=tg_owner,
        name="Second Golden Worker",
    )

    assignment = assign_golden_task(
        golden_task=golden,
        worker=first_worker,
    )

    instance = TaskInstance.objects.create(
        task=golden_task,
        worker=first_worker,
        status=TaskInstance.Status.SUBMITTED,
        nonce_hash="test-submitted-result",
        lease_expires_at=timezone.now() + timedelta(minutes=1),
        result_payload={"result": 30},
        submitted_at=timezone.now(),
    )

    assignment.task_instance = instance
    assignment.status = GoldenTaskAssignment.Status.EXPIRED
    assignment.save(update_fields=["task_instance", "status", "updated_at"])

    golden_task.status = Task.Status.ACTIVE
    golden_task.attempt_count = 1
    golden_task.save(update_fields=["status", "attempt_count"])

    with pytest.raises(ValueError, match="replication slots"):
        assign_golden_task(
            golden_task=golden,
            worker=second_worker,
        )

    assert golden.assignments.count() == 1


@pytest.mark.django_db
def test_golden_assignments_cannot_exceed_replication_factor(
    golden_task,
    tg_owner,
):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    golden_task.job.replication_factor = 2
    golden_task.job.save(update_fields=["replication_factor"])

    workers = []

    for index in range(3):
        worker, _ = create_worker(
            owner=tg_owner,
            name=f"Golden Replication Worker {index}",
        )
        workers.append(worker)

    assign_golden_task(
        golden_task=golden,
        worker=workers[0],
    )
    assign_golden_task(
        golden_task=golden,
        worker=workers[1],
    )

    with pytest.raises(ValueError, match="replication slots"):
        assign_golden_task(
            golden_task=golden,
            worker=workers[2],
        )

    assert golden.assignments.count() == 2


@pytest.fixture
def golden_failed_execution(golden_task, tg_worker):
    worker, _ = tg_worker

    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    assignment = assign_golden_task(
        golden_task=golden,
        worker=worker,
    )

    instance = TaskInstance.objects.create(
        task=golden_task,
        worker=worker,
        status=TaskInstance.Status.INVALID,
        nonce_hash="c" * 64,
        lease_expires_at=timezone.now() + timedelta(minutes=1),
        result_payload={"result": 999},
    )

    assignment.task_instance = instance
    assignment.status = GoldenTaskAssignment.Status.COMPLETED
    assignment.save(
        update_fields=["task_instance", "status", "updated_at"],
    )

    return worker, instance


@pytest.mark.django_db
def test_golden_task_failure_decreases_reputation(golden_failed_execution):
    worker, instance = golden_failed_execution

    reputation, created = record_golden_task_failure(
        worker=worker,
        task_instance=instance,
    )

    assert created is True
    assert reputation.score == 95
    assert reputation.accepted_tasks == 0
    assert reputation.rejected_tasks == 1

    event = ReputationEvent.objects.get(task_instance=instance)
    assert event.worker == worker
    assert event.outcome == ReputationEvent.Outcome.REJECTED
    assert event.score_delta == -5


@pytest.mark.django_db
def test_duplicate_golden_failure_does_not_penalize_twice(
    golden_failed_execution,
):
    worker, instance = golden_failed_execution

    first, first_created = record_golden_task_failure(
        worker=worker,
        task_instance=instance,
    )
    second, second_created = record_golden_task_failure(
        worker=worker,
        task_instance=instance,
    )

    assert first_created is True
    assert second_created is False
    assert first.pk == second.pk
    assert second.score == 95
    assert second.rejected_tasks == 1
    assert ReputationEvent.objects.filter(task_instance=instance).count() == 1


@pytest.mark.django_db
def test_golden_failure_rejects_another_worker(
    golden_failed_execution,
    tg_owner,
):
    worker, instance = golden_failed_execution
    other_worker, _ = create_worker(
        owner=tg_owner,
        name="Unrelated Golden Worker",
    )

    with pytest.raises(ValueError, match="does not belong"):
        record_golden_task_failure(
            worker=other_worker,
            task_instance=instance,
        )

    assert WorkerReputation.objects.count() == 0
    assert ReputationEvent.objects.count() == 0


@pytest.mark.django_db
def test_golden_failure_requires_invalid_execution(golden_failed_execution):
    worker, instance = golden_failed_execution
    instance.status = TaskInstance.Status.SUBMITTED
    instance.save(update_fields=["status"])

    with pytest.raises(ValueError, match="invalid execution"):
        record_golden_task_failure(
            worker=worker,
            task_instance=instance,
        )

    assert WorkerReputation.objects.count() == 0
    assert ReputationEvent.objects.count() == 0
