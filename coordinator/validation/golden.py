import json

from accounts.models import Worker
from django.conf import settings
from django.db import transaction
from jobs.models import Task
from scheduler.models import TaskInstance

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
    Assign a golden task to an eligible worker.

    Supports initial replicated assignments and safe reassignment
    after previous attempts have expired.
    """
    if not isinstance(golden_task, GoldenTask) or golden_task.pk is None:
        raise ValueError("A saved GoldenTask instance is required.")

    if not isinstance(worker, Worker) or worker.pk is None:
        raise ValueError("A saved Worker instance is required.")

    locked_golden_task = GoldenTask.objects.select_for_update().filter(pk=golden_task.pk).first()

    if locked_golden_task is None:
        raise ValueError("Golden task does not exist.")

    task = Task.objects.select_for_update().select_related("job").get(pk=locked_golden_task.task_id)

    locked_worker = Worker.objects.select_for_update().get(pk=worker.pk)

    if not locked_golden_task.is_active:
        raise ValueError("Golden task is not active.")

    if locked_worker.status != Worker.Status.ACTIVE:
        raise ValueError("Worker must be active.")

    if task.attempt_count >= settings.TRUSTGRID_MAX_TASK_ATTEMPTS:
        raise ValueError("Golden task has exhausted its maximum attempts.")

    has_previous_assignments = GoldenTaskAssignment.objects.filter(
        golden_task=locked_golden_task,
    ).exists()

    # Initial assignment must happen before the task is leased.
    if not has_previous_assignments and (
        task.status != Task.Status.PENDING or task.attempt_count != 0
    ):
        raise ValueError("Golden task must not have been leased before assignment.")

    # Reassignment is allowed only while the task remains available.
    if task.status not in (Task.Status.PENDING, Task.Status.ACTIVE):
        raise ValueError("Golden task is not available for assignment.")

    # The initial assignment must happen before the task is leased.
    if not has_previous_assignments and (
        task.status != Task.Status.PENDING or task.attempt_count != 0
    ):
        raise ValueError("Golden task must not have been leased before assignment.")

    # Later assignments are allowed only while the task remains available.
    if task.status not in (Task.Status.PENDING, Task.Status.ACTIVE):
        raise ValueError("Golden task is not available for assignment.")

    if task.attempt_count >= settings.TRUSTGRID_MAX_TASK_ATTEMPTS:
        raise ValueError("Golden task has exhausted its maximum attempts.")

    # Count execution attempts that still occupy replication slots.
    occupied_slots = TaskInstance.objects.filter(
        task=task,
        status__in=[
            TaskInstance.Status.LEASED,
            TaskInstance.Status.RUNNING,
            TaskInstance.Status.SUBMITTED,
            TaskInstance.Status.VALID,
        ],
    ).count()

    # Pending assignments reserve slots before workers lease them.
    # Exclude this worker so the database's unique constraint continues
    # to reject duplicate assignments for the same worker.
    pending_assignments = (
        GoldenTaskAssignment.objects.filter(
            golden_task=locked_golden_task,
            status=GoldenTaskAssignment.Status.PENDING,
        )
        .exclude(
            worker=locked_worker,
        )
        .count()
    )

    if occupied_slots + pending_assignments >= task.job.replication_factor:
        raise ValueError("All golden task replication slots are occupied.")

    return GoldenTaskAssignment.objects.create(
        golden_task=locked_golden_task,
        worker=locked_worker,
    )
