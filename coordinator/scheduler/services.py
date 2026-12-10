import hashlib
import secrets
from datetime import timedelta

from accounts.models import Worker
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from jobs.models import Job, Task
from ledger.services import award_task_reward
from reputation.services import record_task_outcome
from validation.engine import ResultSubmission, ValidationPolicy, ValidationStatus, validate_results
from validation.models import TaskValidation

from .models import TaskInstance


def hash_nonce(nonce):
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()

ACTIVE_ATTEMPT_STATUSES = [
    TaskInstance.Status.LEASED,
    TaskInstance.Status.RUNNING,
    TaskInstance.Status.SUBMITTED,
    TaskInstance.Status.VALID,
]


def update_job_status_if_terminal(job_id, now):
    """Complete or fail a job when all of its tasks are terminal."""
    remaining = Task.objects.filter(job_id=job_id).exclude(
        status__in=[
            Task.Status.COMPLETE,
            Task.Status.FAILED,
        ]
    ).exists()

    if remaining:
        return

    has_failed_tasks = Task.objects.filter(
        job_id=job_id,
        status=Task.Status.FAILED,
    ).exists()

    Job.objects.filter(pk=job_id).update(
        status=Job.Status.FAILED if has_failed_tasks else Job.Status.COMPLETE,
        updated_at=now,
    )


def settle_task_after_attempt_loss(task, now):
    """
    Requeue a task after a lease is lost, or fail it when its
    maximum number of issued attempts has been reached.
    """
    if task.status in (Task.Status.COMPLETE, Task.Status.FAILED):
        return

    has_remaining_attempt = TaskInstance.objects.filter(
        task_id=task.pk,
        status__in=ACTIVE_ATTEMPT_STATUSES,
    ).exists()

    if has_remaining_attempt:
        return

    max_attempts = settings.TRUSTGRID_MAX_TASK_ATTEMPTS

    if task.attempt_count >= max_attempts:
        task.status = Task.Status.FAILED
        task.save(update_fields=["status", "updated_at"])
        update_job_status_if_terminal(task.job_id, now)
    else:
        task.status = Task.Status.PENDING
        task.save(update_fields=["status", "updated_at"])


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

    affected_task_ids = set()

    for instance in expired_instances:
        instance.status = TaskInstance.Status.EXPIRED
        instance.save(update_fields=["status", "updated_at"])
        affected_task_ids.add(instance.task_id)

    # A task remains active if it still has another active lease
    # or a submitted result waiting for validation.
    for task_id in affected_task_ids:
        has_remaining_attempt = TaskInstance.objects.filter(
            task_id=task_id,
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
                TaskInstance.Status.SUBMITTED,
                TaskInstance.Status.VALID,
            ],
        ).exists()

        if not has_remaining_attempt:
            Task.objects.filter(
                pk=task_id,
                status=Task.Status.ACTIVE,
            ).update(status=Task.Status.PENDING)

    # Lock candidate tasks individually. Replication slots are
    # counted only after the task row has been locked.
    selected_task = None

    candidate_task_ids = (
        Task.objects.filter(
            status__in=[
                Task.Status.PENDING,
                Task.Status.ACTIVE,
            ],
            job__status__in=[
                Job.Status.PENDING,
                Job.Status.ACTIVE,
            ],
            job__owner__is_active=True,
        )
        .order_by("created_at", "id")
        .values_list("id", flat=True)
    )

    for task_id in candidate_task_ids:
        task = (
            Task.objects.select_for_update(
                skip_locked=True,
                of=("self",),
            )
            .select_related("job")
            .filter(pk=task_id)
            .first()
        )

        if task is None:
            continue

        replication_factor = task.job.replication_factor

        occupied_slots = TaskInstance.objects.filter(
            task=task,
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
                TaskInstance.Status.SUBMITTED,
                TaskInstance.Status.VALID,
            ],
        ).count()

        if occupied_slots >= replication_factor:
            continue

        already_assigned = TaskInstance.objects.filter(
            task=task,
            worker=worker,
        ).exists()

        if already_assigned:
            continue

        selected_task = task
        break

    if selected_task is None:
        return None

    nonce = secrets.token_urlsafe(32)
    lease_seconds = getattr(settings, "TRUSTGRID_LEASE_SECONDS", 60)

    instance = TaskInstance.objects.create(
        task=selected_task,
        worker=worker,
        nonce_hash=hash_nonce(nonce),
        lease_expires_at=now + timedelta(seconds=lease_seconds),
    )

    selected_task.status = Task.Status.ACTIVE
    selected_task.save(update_fields=["status", "updated_at"])

    Job.objects.filter(pk=selected_task.job_id).update(
        status=Job.Status.ACTIVE,
        updated_at=now,
    )

    worker.last_seen_at = now
    worker.save(update_fields=["last_seen_at", "updated_at"])

    return instance, nonce


@transaction.atomic
def submit_task_result(*, worker, instance_id, nonce, result):
    """
    Store a worker result and evaluate the task's replication quorum.

    Returns (instance, error_code).
    """
    instance = (
        TaskInstance.objects.select_for_update()
        .select_related("task", "task__job", "worker")
        .filter(pk=instance_id)
        .first()
    )

    if instance is None:
        return None, "not_found"

    if instance.worker_id != worker.pk:
        return None, "wrong_worker"

    if instance.status == TaskInstance.Status.EXPIRED:
        return instance, "expired"

    if instance.status not in (
        TaskInstance.Status.LEASED,
        TaskInstance.Status.RUNNING,
    ):
        return None, "already_submitted"

    now = timezone.now()

    if instance.lease_expires_at <= now:
        instance.status = TaskInstance.Status.EXPIRED
        instance.save(update_fields=["status", "updated_at"])

        has_remaining_attempt = TaskInstance.objects.filter(
            task_id=instance.task_id,
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
                TaskInstance.Status.SUBMITTED,
                TaskInstance.Status.VALID,
            ],
        ).exists()

        if not has_remaining_attempt:
            Task.objects.filter(
                pk=instance.task_id,
                status=Task.Status.ACTIVE,
            ).update(status=Task.Status.PENDING)

        return instance, "expired"

    if not secrets.compare_digest(instance.nonce_hash, hash_nonce(nonce)):
        return None, "invalid_nonce"

    # Lock the task so concurrent submissions for different replicas
    # cannot evaluate the same task simultaneously.
    task = Task.objects.select_for_update().select_related("job").get(pk=instance.task_id)

    instance.status = TaskInstance.Status.SUBMITTED
    instance.result_payload = result
    instance.submitted_at = now
    instance.save(
        update_fields=[
            "status",
            "result_payload",
            "submitted_at",
            "updated_at",
        ]
    )

    replication_factor = task.job.replication_factor

    # Single-replica jobs retain the original immediate-acceptance behavior.
    if replication_factor == 1:
        instance.status = TaskInstance.Status.VALID
        instance.save(update_fields=["status", "updated_at"])

        TaskValidation.objects.update_or_create(
            task=task,
            defaults={
                "status": TaskValidation.Status.ACCEPTED,
                "platform_class": instance.worker.platform_class,
                "accepted_result": result,
                "agreeing_worker_ids": [str(worker.pk)],
                "dissenting_worker_ids": [],
                "evaluated_at": now,
            },
        )

        award_task_reward(task_instance=instance)
        record_task_outcome(
            worker=instance.worker,
            task_instance=instance,
            accepted=True,
        )
        task.status = Task.Status.COMPLETE
        task.save(update_fields=["status", "updated_at"])

    else:
        # Collect every submitted result for this task.
        submitted_instances = list(
            TaskInstance.objects.filter(
                task=task,
                status=TaskInstance.Status.SUBMITTED,
            )
            .select_related("worker")
            .order_by("id")
        )

        submissions = [
            ResultSubmission(
                worker_id=str(item.worker_id),
                platform_class=item.worker.platform_class,
                result=item.result_payload,
            )
            for item in submitted_instances
        ]

        # Require at least two agreeing workers for replicated jobs.
        policy = ValidationPolicy(quorum=2)

        decision = validate_results(
            submissions,
            policy=policy,
        )

        if decision.status == ValidationStatus.ACCEPTED:
            agreeing_ids = set(decision.agreeing_worker_ids)

            for submitted_instance in submitted_instances:
                if str(submitted_instance.worker_id) in agreeing_ids:
                    submitted_instance.status = TaskInstance.Status.VALID
                else:
                    submitted_instance.status = TaskInstance.Status.INVALID

                submitted_instance.save(update_fields=["status", "updated_at"])

            # No additional replica is needed after acceptance.
            TaskInstance.objects.filter(
                task=task,
                status__in=[
                    TaskInstance.Status.LEASED,
                    TaskInstance.Status.RUNNING,
                ],
            ).update(
                status=TaskInstance.Status.ABANDONED,
                updated_at=now,
            )

            TaskValidation.objects.update_or_create(
                task=task,
                defaults={
                    "status": TaskValidation.Status.ACCEPTED,
                    "platform_class": decision.platform_class,
                    "accepted_result": decision.accepted_result,
                    "agreeing_worker_ids": list(decision.agreeing_worker_ids),
                    "dissenting_worker_ids": list(decision.dissenting_worker_ids),
                    "evaluated_at": now,
                },
            )
            # Reward only workers whose results reached the accepted quorum.
            # Reward and increase reputation for agreeing workers.
            # Penalize only workers explicitly identified as dissenting.
            dissenting_ids = set(decision.dissenting_worker_ids)

            for submitted_instance in submitted_instances:
                worker_id = str(submitted_instance.worker_id)

                if submitted_instance.status == TaskInstance.Status.VALID:
                    award_task_reward(task_instance=submitted_instance)

                    record_task_outcome(
                        worker=submitted_instance.worker,
                        task_instance=submitted_instance,
                        accepted=True,
                    )

                elif worker_id in dissenting_ids:
                    record_task_outcome(
                        worker=submitted_instance.worker,
                        task_instance=submitted_instance,
                        accepted=False,
                    )

            task.status = Task.Status.COMPLETE
            task.save(update_fields=["status", "updated_at"])

        elif len(submitted_instances) >= replication_factor:
            # All requested replicas have submitted, but no quorum
            # was reached. This task requires manual investigation.
            all_worker_ids = sorted(str(item.worker_id) for item in submitted_instances)

            for submitted_instance in submitted_instances:
                submitted_instance.status = TaskInstance.Status.INVALID
                submitted_instance.save(update_fields=["status", "updated_at"])

            TaskValidation.objects.update_or_create(
                task=task,
                defaults={
                    "status": TaskValidation.Status.DISPUTED,
                    "platform_class": None,
                    "accepted_result": None,
                    "agreeing_worker_ids": [],
                    "dissenting_worker_ids": all_worker_ids,
                    "evaluated_at": now,
                },
            )

            task.status = Task.Status.FAILED
            task.save(update_fields=["status", "updated_at"])

        else:
            # More replicas are needed before making a final decision.
            TaskValidation.objects.update_or_create(
                task=task,
                defaults={
                    "status": TaskValidation.Status.PENDING,
                    "platform_class": None,
                    "accepted_result": None,
                    "agreeing_worker_ids": [],
                    "dissenting_worker_ids": list(decision.dissenting_worker_ids),
                    "evaluated_at": now,
                },
            )

    # Update the job only when all its tasks have reached terminal states.
    remaining = (
        Task.objects.filter(
            job_id=task.job_id,
        )
        .exclude(
            status__in=[
                Task.Status.COMPLETE,
                Task.Status.FAILED,
            ]
        )
        .exists()
    )

    if not remaining:
        has_failed_tasks = Task.objects.filter(
            job_id=task.job_id,
            status=Task.Status.FAILED,
        ).exists()

        Job.objects.filter(pk=task.job_id).update(
            status=(Job.Status.FAILED if has_failed_tasks else Job.Status.COMPLETE),
            updated_at=now,
        )

    worker.last_seen_at = now
    worker.save(update_fields=["last_seen_at", "updated_at"])

    instance.refresh_from_db()

    return instance, None


@transaction.atomic
def recover_offline_worker_tasks(now=None):
    """
    Expire active task leases belonging to offline workers.

    Return unfinished tasks to PENDING only when no other active
    or submitted attempt remains.
    """
    now = now or timezone.now()

    offline_instances = list(
        TaskInstance.objects.select_for_update()
        .filter(
            worker__status=Worker.Status.OFFLINE,
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
            ],
        )
        .select_related("task")
        .order_by("id")
    )

    affected_task_ids = set()

    for instance in offline_instances:
        instance.status = TaskInstance.Status.EXPIRED
        instance.save(update_fields=["status", "updated_at"])
        affected_task_ids.add(instance.task_id)

    for task_id in sorted(affected_task_ids):
        task = Task.objects.select_for_update().filter(pk=task_id).first()

        if task is None or task.status in (
            Task.Status.COMPLETE,
            Task.Status.FAILED,
        ):
            continue

        has_remaining_attempt = TaskInstance.objects.filter(
            task_id=task_id,
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
                TaskInstance.Status.SUBMITTED,
                TaskInstance.Status.VALID,
            ],
        ).exists()

        if not has_remaining_attempt:
            Task.objects.filter(
                pk=task_id,
                status=Task.Status.ACTIVE,
            ).update(
                status=Task.Status.PENDING,
                updated_at=now,
            )

    return len(offline_instances)
