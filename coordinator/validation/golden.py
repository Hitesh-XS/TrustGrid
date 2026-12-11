import json

from accounts.models import Worker
from django.db import transaction
from jobs.models import Task

from .models import GoldenTask, GoldenTaskAssignment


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


@transaction.atomic
def assign_golden_task(*, golden_task, worker):
    """
    Assign an unstarted golden task to one eligible worker.

    The task row is locked so assignment cannot race with task leasing.
    """
    if not isinstance(golden_task, GoldenTask) or golden_task.pk is None:
        raise ValueError("A saved GoldenTask instance is required.")

    if not isinstance(worker, Worker) or worker.pk is None:
        raise ValueError("A saved Worker instance is required.")

    locked_golden_task = (
        GoldenTask.objects.select_for_update()
        .select_related("task")
        .filter(pk=golden_task.pk)
        .first()
    )

    if locked_golden_task is None:
        raise ValueError("Golden task does not exist.")

    task = Task.objects.select_for_update().get(
        pk=locked_golden_task.task_id,
    )

    locked_worker = Worker.objects.select_for_update().get(pk=worker.pk)

    if not locked_golden_task.is_active:
        raise ValueError("Golden task is not active.")

    if task.status != Task.Status.PENDING or task.attempt_count != 0:
        raise ValueError("Golden task must not have been leased.")

    if locked_worker.status != Worker.Status.ACTIVE:
        raise ValueError("Worker must be active.")

    return GoldenTaskAssignment.objects.create(
        golden_task=locked_golden_task,
        worker=locked_worker,
    )
