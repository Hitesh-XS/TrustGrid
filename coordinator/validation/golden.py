import json

from django.db import transaction
from jobs.models import Task

from .models import GoldenTask


@transaction.atomic
def register_golden_task(*, task, reference_result):
    """
    Register a trusted expected result for an unstarted task.

    Locking the task prevents a concurrent lease from being issued
    while the golden reference is being registered.
    """
    if not isinstance(task, Task) or task.pk is None:
        raise ValueError("A saved Task instance is required.")

    task = Task.objects.select_for_update().get(pk=task.pk)

    if task.status != Task.Status.PENDING or task.attempt_count != 0:
        raise ValueError("Golden references can only be registered before leasing.")

    if not isinstance(task.input_payload, dict):
        raise ValueError("Task input must be a dictionary.")

    task_type = task.input_payload.get("task_type")

    if not isinstance(task_type, str) or not task_type.strip():
        raise ValueError("Task input must contain a valid task_type.")

    if not isinstance(reference_result, dict):
        raise ValueError("Reference result must be a dictionary.")

    try:
        json.dumps(reference_result, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("Reference result must contain valid JSON values.") from exc

    return GoldenTask.objects.create(
        task=task,
        task_type=task_type.strip().lower(),
        reference_result=reference_result,
    )
