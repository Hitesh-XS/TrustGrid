from django.db import IntegrityError, transaction

from .models import ReputationEvent, WorkerReputation

ACCEPTED_REWARD = 1
REJECTED_PENALTY = 5


@transaction.atomic
def record_task_outcome(*, worker, task_instance, accepted):
    """
    Record one validated execution outcome and update worker reputation.

    Returns:
        (reputation, created)
    """
    if task_instance.worker_id != worker.pk:
        raise ValueError("Task execution does not belong to this worker.")

    if isinstance(accepted, bool) is False:
        raise ValueError("Accepted must be a boolean.")

    if ReputationEvent.objects.filter(task_instance=task_instance).exists():
        reputation = WorkerReputation.objects.get(worker=worker)
        return reputation, False

    reputation, _ = WorkerReputation.objects.get_or_create(
        worker=worker,
    )

    reputation = WorkerReputation.objects.select_for_update().get(
        pk=reputation.pk,
    )

    score_delta = ACCEPTED_REWARD if accepted else -REJECTED_PENALTY
    outcome = ReputationEvent.Outcome.ACCEPTED if accepted else ReputationEvent.Outcome.REJECTED

    reputation.score = max(0, min(1000, reputation.score + score_delta))

    if accepted:
        reputation.accepted_tasks += 1
    else:
        reputation.rejected_tasks += 1

    try:
        ReputationEvent.objects.create(
            worker=worker,
            task_instance=task_instance,
            outcome=outcome,
            score_delta=score_delta,
        )
    except IntegrityError:
        # A concurrent transaction already recorded this execution.
        reputation.refresh_from_db()
        return reputation, False

    reputation.save(
        update_fields=[
            "score",
            "accepted_tasks",
            "rejected_tasks",
            "updated_at",
        ],
    )

    return reputation, True
