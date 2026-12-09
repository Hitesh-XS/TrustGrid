from django.db import transaction
from django.db.models import F

from accounts.models import Worker

from .models import WorkerReputation


ACCEPTED_REWARD = 1
REJECTED_PENALTY = 5


@transaction.atomic
def record_task_outcome(*, worker, task_instance, accepted):
    """
    Update worker reputation for a validated task execution.

    Returns:
        (reputation, created)
    """
    if task_instance.worker_id != worker.pk:
        raise ValueError("Task execution does not belong to this worker.")

    reputation, _ = WorkerReputation.objects.get_or_create(
        worker=worker,
    )

    # Lock the reputation row to prevent concurrent lost updates.
    reputation = WorkerReputation.objects.select_for_update().get(
        pk=reputation.pk,
    )

    if accepted:
        reputation.score = min(1000, reputation.score + ACCEPTED_REWARD)
        reputation.accepted_tasks += 1
    else:
        reputation.score = max(0, reputation.score - REJECTED_PENALTY)
        reputation.rejected_tasks += 1

    reputation.save(
        update_fields=[
            "score",
            "accepted_tasks",
            "rejected_tasks",
            "updated_at",
        ],
    )

    return reputation, True
