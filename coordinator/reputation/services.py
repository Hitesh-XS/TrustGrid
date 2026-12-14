from django.db import transaction
from scheduler.models import TaskInstance
from validation.models import GoldenTaskAssignment, TaskValidation

from .models import ReputationEvent, WorkerReputation

ACCEPTED_REWARD = 1
REJECTED_PENALTY = 5


def _get_locked_execution(*, worker, task_instance):
    if worker is None or getattr(worker, "pk", None) is None:
        raise ValueError("A saved worker is required.")

    if task_instance is None or getattr(task_instance, "pk", None) is None:
        raise ValueError("A saved task execution is required.")

    instance = TaskInstance.objects.select_for_update().filter(pk=task_instance.pk).first()

    if instance is None:
        raise ValueError("Task execution does not exist.")

    if instance.worker_id != worker.pk:
        raise ValueError("Task execution does not belong to this worker.")

    return instance


def _get_locked_reputation(*, worker):
    reputation, _ = WorkerReputation.objects.get_or_create(
        worker=worker,
    )

    return WorkerReputation.objects.select_for_update().get(
        pk=reputation.pk,
    )


@transaction.atomic
def record_task_outcome(*, worker, task_instance, accepted, validation=None):
    """
    Record one coordinator-validated execution outcome.

    Returns:
        (reputation, created)
    """
    if not isinstance(accepted, bool):
        raise ValueError("Accepted must be a boolean.")

    instance = _get_locked_execution(
        worker=worker,
        task_instance=task_instance,
    )

    reputation = _get_locked_reputation(worker=worker)

    existing_event = ReputationEvent.objects.filter(
        task_instance=instance,
    ).first()

    if existing_event is not None:
        if existing_event.worker_id != instance.worker_id:
            raise ValueError("Existing reputation event has the wrong worker.")

        return reputation, False

    persisted_validation = TaskValidation.objects.filter(
        task_id=instance.task_id,
    ).first()

    if persisted_validation is None:
        raise ValueError("Task does not have validation.")

    if validation is not None:
        if (
            getattr(validation, "pk", None) != persisted_validation.pk
            or getattr(validation, "task_id", None) != instance.task_id
        ):
            raise ValueError("Validation does not match the persisted task validation.")

    if persisted_validation.status != TaskValidation.Status.ACCEPTED:
        raise ValueError("Task does not have accepted validation.")

    worker_id = str(instance.worker_id)

    if accepted:
        if instance.status != TaskInstance.Status.VALID:
            raise ValueError("Accepted outcome requires a valid execution.")

        if worker_id not in persisted_validation.agreeing_worker_ids:
            raise ValueError("Worker is not in the agreeing validation group.")

        score_delta = ACCEPTED_REWARD
        outcome = ReputationEvent.Outcome.ACCEPTED

    else:
        if instance.status != TaskInstance.Status.INVALID:
            raise ValueError("Rejected outcome requires an invalid execution.")

        if worker_id not in persisted_validation.dissenting_worker_ids:
            raise ValueError("Worker is not in the dissenting validation group.")

        score_delta = -REJECTED_PENALTY
        outcome = ReputationEvent.Outcome.REJECTED

    reputation.score = max(0, min(1000, reputation.score + score_delta))

    if accepted:
        reputation.accepted_tasks += 1
    else:
        reputation.rejected_tasks += 1

    ReputationEvent.objects.create(
        worker_id=instance.worker_id,
        task_instance=instance,
        outcome=outcome,
        score_delta=score_delta,
    )

    reputation.save(
        update_fields=[
            "score",
            "accepted_tasks",
            "rejected_tasks",
            "updated_at",
        ],
    )

    return reputation, True


@transaction.atomic
def record_golden_task_failure(*, worker, task_instance):
    """
    Record a failed golden-task execution.

    Golden references independently establish correctness, so this
    does not require an accepted quorum validation.
    """
    instance = _get_locked_execution(
        worker=worker,
        task_instance=task_instance,
    )

    if instance.status != TaskInstance.Status.INVALID:
        raise ValueError("Golden-task failure requires an invalid execution.")

    assignment_exists = GoldenTaskAssignment.objects.filter(
        task_instance=instance,
        worker_id=instance.worker_id,
        status=GoldenTaskAssignment.Status.COMPLETED,
    ).exists()

    if not assignment_exists:
        raise ValueError("Execution does not have a completed golden assignment.")

    reputation = _get_locked_reputation(worker=worker)

    existing_event = ReputationEvent.objects.filter(
        task_instance=instance,
    ).first()

    if existing_event is not None:
        if existing_event.worker_id != instance.worker_id:
            raise ValueError("Existing reputation event has the wrong worker.")

        return reputation, False

    reputation.score = max(0, reputation.score - REJECTED_PENALTY)
    reputation.rejected_tasks += 1

    ReputationEvent.objects.create(
        worker_id=instance.worker_id,
        task_instance=instance,
        outcome=ReputationEvent.Outcome.REJECTED,
        score_delta=-REJECTED_PENALTY,
    )

    reputation.save(
        update_fields=[
            "score",
            "rejected_tasks",
            "updated_at",
        ],
    )

    return reputation, True
