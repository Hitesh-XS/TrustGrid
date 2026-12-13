from django.db import transaction
from scheduler.models import TaskInstance
from validation.models import GoldenTaskAssignment, TaskValidation

from .models import ReputationEvent, WorkerReputation

ACCEPTED_REWARD = 1
REJECTED_PENALTY = 5


@transaction.atomic
def record_task_outcome(*, worker, task_instance, accepted, validation=None):
    """
    Record one coordinator-validated execution outcome.

    Returns:
        (reputation, created)
    """
    if not isinstance(accepted, bool):
        raise ValueError("Accepted must be a boolean.")

    if task_instance.worker_id != worker.pk:
        raise ValueError("Task execution does not belong to this worker.")

    reputation, _ = WorkerReputation.objects.get_or_create(
        worker=worker,
    )

    reputation = WorkerReputation.objects.select_for_update().get(
        pk=reputation.pk,
    )

    # An existing event makes retries idempotent.
    if ReputationEvent.objects.filter(task_instance=task_instance).exists():
        return reputation, False

    if validation is None:
        validation = TaskValidation.objects.filter(
            task_id=task_instance.task_id,
            status=TaskValidation.Status.ACCEPTED,
        ).first()

    if validation is None or validation.status != TaskValidation.Status.ACCEPTED:
        raise ValueError("Task does not have accepted validation.")

    if validation.task_id != task_instance.task_id:
        raise ValueError("Validation belongs to another task.")

    worker_id = str(worker.pk)

    if accepted:
        if task_instance.status != TaskInstance.Status.VALID:
            raise ValueError("Accepted outcome requires a valid execution.")

        if worker_id not in validation.agreeing_worker_ids:
            raise ValueError("Worker is not in the agreeing validation group.")

        score_delta = ACCEPTED_REWARD
        outcome = ReputationEvent.Outcome.ACCEPTED

    else:
        if task_instance.status != TaskInstance.Status.INVALID:
            raise ValueError("Rejected outcome requires an invalid execution.")

        if worker_id not in validation.dissenting_worker_ids:
            raise ValueError("Worker is not in the dissenting validation group.")

        score_delta = -REJECTED_PENALTY
        outcome = ReputationEvent.Outcome.REJECTED

    reputation.score = max(0, min(1000, reputation.score + score_delta))

    if accepted:
        reputation.accepted_tasks += 1
    else:
        reputation.rejected_tasks += 1

    ReputationEvent.objects.create(
        worker=worker,
        task_instance=task_instance,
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
    if task_instance.worker_id != worker.pk:
        raise ValueError("Task execution does not belong to this worker.")

    if task_instance.status != TaskInstance.Status.INVALID:
        raise ValueError("Golden-task failure requires an invalid execution.")

    assignment_exists = GoldenTaskAssignment.objects.filter(
        task_instance=task_instance,
        worker=worker,
        status=GoldenTaskAssignment.Status.COMPLETED,
    ).exists()

    if not assignment_exists:
        raise ValueError("Execution does not have a completed golden assignment.")

    reputation, _ = WorkerReputation.objects.get_or_create(
        worker=worker,
    )

    reputation = WorkerReputation.objects.select_for_update().get(
        pk=reputation.pk,
    )

    # Keep reputation updates idempotent.
    if ReputationEvent.objects.filter(task_instance=task_instance).exists():
        return reputation, False

    reputation.score = max(0, reputation.score - REJECTED_PENALTY)
    reputation.rejected_tasks += 1

    ReputationEvent.objects.create(
        worker=worker,
        task_instance=task_instance,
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
