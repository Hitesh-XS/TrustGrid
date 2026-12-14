import pytest
from django.utils import timezone
from jobs.models import Job, Task
from reputation.models import ReputationEvent, WorkerReputation
from reputation.services import record_task_outcome
from scheduler.models import TaskInstance
from validation.models import TaskValidation


@pytest.fixture
def reputation_execution(tg_owner, tg_worker):
    worker, _ = tg_worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Reputation Test Job",
        task_count=1,
    )

    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [2, 3]},
        status=Task.Status.COMPLETE,
    )

    instance = TaskInstance.objects.create(
        task=task,
        worker=worker,
        status=TaskInstance.Status.VALID,
        nonce_hash="b" * 64,
        lease_expires_at=timezone.now(),
        result_payload={"value": 5},
    )
    TaskValidation.objects.create(
        task=task,
        status=TaskValidation.Status.ACCEPTED,
        platform_class=worker.platform_class,
        accepted_result={"value": 5},
        agreeing_worker_ids=[str(worker.pk)],
        dissenting_worker_ids=[],
        evaluated_at=timezone.now(),
    )

    return worker, task, instance


@pytest.mark.django_db
def test_accepted_execution_increases_reputation(reputation_execution):
    worker, _, instance = reputation_execution

    reputation, created = record_task_outcome(
        worker=worker,
        task_instance=instance,
        accepted=True,
    )

    assert created is True
    assert reputation.score == 101
    assert reputation.accepted_tasks == 1
    assert reputation.rejected_tasks == 0

    event = ReputationEvent.objects.get(task_instance=instance)
    assert event.outcome == ReputationEvent.Outcome.ACCEPTED
    assert event.score_delta == 1


@pytest.mark.django_db
def test_rejected_execution_decreases_reputation(reputation_execution):
    worker, task, instance = reputation_execution

    instance.status = TaskInstance.Status.INVALID
    instance.save(update_fields=["status"])

    validation = TaskValidation.objects.get(task=task)
    validation.agreeing_worker_ids = []
    validation.dissenting_worker_ids = [str(worker.pk)]
    validation.save(update_fields=["agreeing_worker_ids", "dissenting_worker_ids"])

    reputation, created = record_task_outcome(
        worker=worker,
        task_instance=instance,
        accepted=False,
    )

    assert created is True
    assert reputation.score == 95
    assert reputation.accepted_tasks == 0
    assert reputation.rejected_tasks == 1

    event = ReputationEvent.objects.get(task_instance=instance)
    assert event.outcome == ReputationEvent.Outcome.REJECTED
    assert event.score_delta == -5


@pytest.mark.django_db
def test_duplicate_outcome_does_not_change_reputation_again(
    reputation_execution,
):
    worker, _, instance = reputation_execution

    first, first_created = record_task_outcome(
        worker=worker,
        task_instance=instance,
        accepted=True,
    )

    second, second_created = record_task_outcome(
        worker=worker,
        task_instance=instance,
        accepted=False,
    )

    assert first_created is True
    assert second_created is False
    assert first.pk == second.pk
    assert second.score == 101
    assert second.accepted_tasks == 1
    assert second.rejected_tasks == 0
    assert ReputationEvent.objects.count() == 1


@pytest.mark.django_db
def test_reputation_score_cannot_exceed_1000(reputation_execution):
    worker, _, instance = reputation_execution

    WorkerReputation.objects.create(
        worker=worker,
        score=1000,
    )

    reputation, _ = record_task_outcome(
        worker=worker,
        task_instance=instance,
        accepted=True,
    )

    assert reputation.score == 1000


@pytest.mark.django_db
def test_reputation_score_cannot_drop_below_zero(reputation_execution):
    worker, task, instance = reputation_execution

    instance.status = TaskInstance.Status.INVALID
    instance.save(update_fields=["status"])

    validation = TaskValidation.objects.get(task=task)
    validation.agreeing_worker_ids = []
    validation.dissenting_worker_ids = [str(worker.pk)]
    validation.save(update_fields=["agreeing_worker_ids", "dissenting_worker_ids"])

    WorkerReputation.objects.create(
        worker=worker,
        score=0,
    )

    reputation, created = record_task_outcome(
        worker=worker,
        task_instance=instance,
        accepted=False,
    )

    assert created is True
    assert reputation.score == 0
    assert reputation.rejected_tasks == 1


@pytest.mark.django_db
def test_another_worker_cannot_record_execution_outcome(
    reputation_execution,
    tg_owner,
):
    from accounts.services import create_worker

    _, _, instance = reputation_execution
    other_worker, _ = create_worker(tg_owner, "Unrelated Reputation Worker")

    with pytest.raises(ValueError, match="does not belong"):
        record_task_outcome(
            worker=other_worker,
            task_instance=instance,
            accepted=True,
        )

    assert WorkerReputation.objects.count() == 0
    assert ReputationEvent.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("accepted", [1, 0, "true", None])
def test_non_boolean_outcome_is_rejected(reputation_execution, accepted):
    worker, _, instance = reputation_execution

    with pytest.raises(ValueError, match="must be a boolean"):
        record_task_outcome(
            worker=worker,
            task_instance=instance,
            accepted=accepted,
        )

    assert WorkerReputation.objects.count() == 0
    assert ReputationEvent.objects.count() == 0


@pytest.mark.django_db
def test_modified_in_memory_validation_cannot_override_persisted_validation(
    reputation_execution,
):
    worker, task, instance = reputation_execution

    validation = TaskValidation.objects.get(task=task)
    validation.status = TaskValidation.Status.DISPUTED
    validation.agreeing_worker_ids = []
    validation.dissenting_worker_ids = [str(worker.pk)]

    reputation, created = record_task_outcome(
        worker=worker,
        task_instance=instance,
        accepted=True,
        validation=validation,
    )

    assert created is True
    assert reputation.score == 101
    assert reputation.accepted_tasks == 1
    assert ReputationEvent.objects.filter(
        task_instance=instance,
        outcome=ReputationEvent.Outcome.ACCEPTED,
    ).exists()


@pytest.mark.django_db
def test_stale_execution_object_cannot_override_persisted_status(
    reputation_execution,
):
    worker, _, instance = reputation_execution

    # The in-memory object still says VALID.
    assert instance.status == TaskInstance.Status.VALID

    # Change the actual database record.
    TaskInstance.objects.filter(pk=instance.pk).update(
        status=TaskInstance.Status.INVALID,
    )

    with pytest.raises(ValueError, match="requires a valid execution"):
        record_task_outcome(
            worker=worker,
            task_instance=instance,
            accepted=True,
        )

    assert WorkerReputation.objects.count() == 0
    assert ReputationEvent.objects.count() == 0


@pytest.mark.django_db
def test_existing_event_for_another_worker_is_rejected(
    reputation_execution,
    tg_owner,
):
    worker, _, instance = reputation_execution

    other_worker, _ = create_worker(
        owner=tg_owner,
        name="Incorrect Event Worker",
    )

    ReputationEvent.objects.create(
        worker=other_worker,
        task_instance=instance,
        outcome=ReputationEvent.Outcome.ACCEPTED,
        score_delta=1,
    )

    with pytest.raises(ValueError, match="wrong worker"):
        record_task_outcome(
            worker=worker,
            task_instance=instance,
            accepted=True,
        )

    assert WorkerReputation.objects.count() == 0
    assert ReputationEvent.objects.count() == 1
