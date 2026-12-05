import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from jobs.models import Job, Task

from .models import TaskInstance


def hash_nonce(nonce):
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


@transaction.atomic
def lease_next_task(worker):
    now = timezone.now()

    # Expire leases that were not completed in time.
    expired_instances = list(
        TaskInstance.objects.select_for_update()
        .filter(
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
            ],
            lease_expires_at__lte=now,
        )
        .select_related("task")
    )

    for instance in expired_instances:
        instance.status = TaskInstance.Status.EXPIRED
        instance.save(update_fields=["status", "updated_at"])

        Task.objects.filter(
            pk=instance.task_id,
            status=Task.Status.ACTIVE,
        ).update(status=Task.Status.PENDING)

    # Claim one pending task. SKIP LOCKED lets concurrent workers
    # skip tasks already claimed by another transaction.

    task = (
        Task.objects.select_for_update(
            skip_locked=True,
            of=("self",),
        )
        .filter(
            status=Task.Status.PENDING,
            job__status__in=[Job.Status.PENDING, Job.Status.ACTIVE],
            job__owner__is_active=True,
        )
        .order_by("created_at", "id")
        .first()
    )

    if task is None:
        return None

    nonce = secrets.token_urlsafe(32)
    lease_seconds = getattr(settings, "TRUSTGRID_LEASE_SECONDS", 60)

    instance = TaskInstance.objects.create(
        task=task,
        worker=worker,
        nonce_hash=hash_nonce(nonce),
        lease_expires_at=now + timedelta(seconds=lease_seconds),
    )

    task.status = Task.Status.ACTIVE
    task.save(update_fields=["status", "updated_at"])

    Job.objects.filter(pk=task.job_id).update(
        status=Job.Status.ACTIVE,
        updated_at=now,
    )

    worker.last_seen_at = now
    worker.save(update_fields=["last_seen_at", "updated_at"])

    return instance, nonce


@transaction.atomic
def submit_task_result(*, worker, instance_id, nonce, result):
    """
    Returns (instance, error_code).
    Error codes are returned instead of raised inside the transaction
    so expiry changes can be committed.
    """
    instance = (
        TaskInstance.objects.select_for_update()
        .select_related("task", "task__job")
        .filter(pk=instance_id)
        .first()
    )

    if instance is None:
        return None, "not_found"

    if instance.worker_id != worker.pk:
        return None, "wrong_worker"

    if instance.status not in (
        TaskInstance.Status.LEASED,
        TaskInstance.Status.RUNNING,
    ):
        return None, "already_submitted"

    if instance.lease_expires_at <= timezone.now():
        instance.status = TaskInstance.Status.EXPIRED
        instance.save(update_fields=["status", "updated_at"])

        Task.objects.filter(
            pk=instance.task_id,
            status=Task.Status.ACTIVE,
        ).update(status=Task.Status.PENDING)

        return instance, "expired"

    if not secrets.compare_digest(instance.nonce_hash, hash_nonce(nonce)):
        return None, "invalid_nonce"

    instance.status = TaskInstance.Status.SUBMITTED
    instance.result_payload = result
    instance.submitted_at = timezone.now()
    instance.save(
        update_fields=[
            "status",
            "result_payload",
            "submitted_at",
            "updated_at",
        ]
    )

    # Single-replica phase: an accepted submission completes the task.
    Task.objects.filter(pk=instance.task_id).update(
        status=Task.Status.COMPLETE,
        updated_at=timezone.now(),
    )

    remaining = (
        Task.objects.filter(
            job_id=instance.task.job_id,
        )
        .exclude(status=Task.Status.COMPLETE)
        .exists()
    )

    if not remaining:
        Job.objects.filter(pk=instance.task.job_id).update(
            status=Job.Status.COMPLETE,
            updated_at=timezone.now(),
        )

    worker.last_seen_at = timezone.now()
    worker.save(update_fields=["last_seen_at", "updated_at"])

    return instance, None
