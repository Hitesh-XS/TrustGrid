import hashlib
import secrets
from datetime import timedelta

from accounts.models import Worker
from django.conf import settings
from django.db import transaction
from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from jobs.models import Job, Task
from ledger.services import award_task_reward
from reputation.services import record_golden_task_failure, record_task_outcome
from validation.engine import (
    ResultSubmission,
    ValidationPolicy,
    ValidationStatus,
    results_agree,
    validate_results,
)
from validation.models import GoldenTask, GoldenTaskAssignment, TaskValidation

from .models import TaskInstance


def hash_nonce(nonce):
    return hashlib.sha256(nonce.encode("utf-8")).hexdigest()


def touch_worker_if_due(*, worker, now):
    """
    Update task-driven worker liveness at most once every 15 seconds.

    Dedicated heartbeat requests remain unconditional.
    """
    cutoff = now - timedelta(seconds=15)

    Worker.objects.filter(pk=worker.pk).filter(
        Q(last_seen_at__isnull=True) | Q(last_seen_at__lte=cutoff),
    ).update(
        last_seen_at=now,
        updated_at=now,
    )


def expire_golden_assignment(instance, now):
    """Mark a golden assignment expired when its lease is lost."""
    GoldenTaskAssignment.objects.filter(
        task_instance=instance,
        status=GoldenTaskAssignment.Status.LEASED,
    ).update(
        status=GoldenTaskAssignment.Status.EXPIRED,
        updated_at=now,
    )


def complete_golden_assignment(instance, now):
    """Mark a golden assignment completed after result submission."""
    GoldenTaskAssignment.objects.filter(
        task_instance=instance,
        status=GoldenTaskAssignment.Status.LEASED,
    ).update(
        status=GoldenTaskAssignment.Status.COMPLETED,
        updated_at=now,
    )


def get_golden_assignment(instance):
    """Return the completed golden assignment for a submitted instance."""
    return (
        GoldenTaskAssignment.objects.select_related("golden_task")
        .filter(
            task_instance=instance,
            status=GoldenTaskAssignment.Status.COMPLETED,
        )
        .first()
    )


def transition_task_to_terminal(*, task, status, now):
    """
    Atomically move a task to COMPLETE or FAILED exactly once.

    Update the parent job's terminal counters and status in the
    same transaction. The caller must already hold the task lock.
    """
    if status not in (Task.Status.COMPLETE, Task.Status.FAILED):
        raise ValueError("Task terminal status must be COMPLETE or FAILED.")

    updated = Task.objects.filter(
        pk=task.pk,
        status__in=[
            Task.Status.PENDING,
            Task.Status.ACTIVE,
        ],
    ).update(
        status=status,
        updated_at=now,
    )

    if not updated:
        return False

    failed_increment = 1 if status == Task.Status.FAILED else 0

    if status == Task.Status.FAILED:
        final_job_status = Value(Job.Status.FAILED)
    else:
        final_job_status = Case(
            When(
                failed_task_count__gt=0,
                then=Value(Job.Status.FAILED),
            ),
            default=Value(Job.Status.COMPLETE),
        )

    Job.objects.filter(pk=task.job_id).update(
        terminal_task_count=F("terminal_task_count") + 1,
        failed_task_count=F("failed_task_count") + failed_increment,
        status=Case(
            When(
                terminal_task_count=F("task_count") - 1,
                status__in=[
                    Job.Status.PENDING,
                    Job.Status.ACTIVE,
                ],
                then=final_job_status,
            ),
            default=F("status"),
        ),
        updated_at=now,
    )

    task.status = status
    task.updated_at = now
    return True


def settle_task_after_attempt_loss(task, now):
    """
    Requeue a task after a lease is lost, or fail it when no
    further useful attempts can be issued.
    """
    if task.status in (Task.Status.COMPLETE, Task.Status.FAILED):
        return

    has_active_lease = TaskInstance.objects.filter(
        task_id=task.pk,
        status__in=[
            TaskInstance.Status.LEASED,
            TaskInstance.Status.RUNNING,
        ],
    ).exists()

    if has_active_lease:
        return

    submitted_instances = TaskInstance.objects.filter(
        task_id=task.pk,
        status=TaskInstance.Status.SUBMITTED,
    )

    has_submitted_results = submitted_instances.exists()
    max_attempts = settings.TRUSTGRID_MAX_TASK_ATTEMPTS

    if task.attempt_count >= max_attempts:
        if has_submitted_results:
            submitted_instances.update(
                status=TaskInstance.Status.INVALID,
                updated_at=now,
            )

            TaskValidation.objects.filter(task=task).update(
                status=TaskValidation.Status.DISPUTED,
                evaluated_at=now,
            )

        transition_task_to_terminal(
            task=task,
            status=Task.Status.FAILED,
            now=now,
        )
        return

    if has_submitted_results:
        return

    task.status = Task.Status.PENDING
    task.save(update_fields=["status", "updated_at"])


@transaction.atomic
def lease_next_task(worker):
    now = timezone.now()

    worker = (
        Worker.objects.select_for_update(of=("self",))
        .filter(
            pk=worker.pk,
            status=Worker.Status.ACTIVE,
            owner__is_active=True,
        )
        .first()
    )

    if worker is None:
        return None

    # Expire a bounded batch of overdue leases. skip_locked allows
    # concurrent schedulers to process different expired instances.
    expiry_batch_size = max(
        1,
        settings.TRUSTGRID_EXPIRY_BATCH_SIZE,
    )

    expired_instances = list(
        TaskInstance.objects.select_for_update(
            skip_locked=True,
            of=("self",),
        )
        .filter(
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
            ],
            lease_expires_at__lte=now,
        )
        .order_by("lease_expires_at", "id")[:expiry_batch_size]
        .select_related("task")
    )

    affected_task_ids = set()

    for instance in expired_instances:
        instance.status = TaskInstance.Status.EXPIRED
        instance.save(update_fields=["status", "updated_at"])

        expire_golden_assignment(instance, now)

        affected_task_ids.add(instance.task_id)

    # Re-evaluate tasks whose leases expired.
    for task_id in sorted(affected_task_ids):
        task = Task.objects.select_for_update().filter(pk=task_id).first()

        if task is not None:
            settle_task_after_attempt_loss(task, now)

    # Lock candidate tasks individually. Replication slots are
    # counted only after the task row has been locked.
    selected_task = None

    golden_reference_exists = GoldenTask.objects.filter(
        task_id=OuterRef("pk"),
    )

    pending_assignment_exists = GoldenTaskAssignment.objects.filter(
        golden_task__task_id=OuterRef("pk"),
        worker=worker,
        status=GoldenTaskAssignment.Status.PENDING,
    )

    worker_instance_exists = TaskInstance.objects.filter(
        task_id=OuterRef("pk"),
        worker=worker,
    )

    occupied_instance_counts = (
        TaskInstance.objects.filter(
            task_id=OuterRef("pk"),
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
                TaskInstance.Status.SUBMITTED,
                TaskInstance.Status.VALID,
            ],
        )
        .order_by()
        .values("task_id")
        .annotate(total=Count("id"))
        .values("total")[:1]
    )

    candidate_task_ids = (
        Task.objects.annotate(
            has_golden_reference=Exists(golden_reference_exists),
            has_pending_golden_assignment=Exists(pending_assignment_exists),
            has_worker_instance=Exists(worker_instance_exists),
            occupied_slots=Coalesce(
                Subquery(
                    occupied_instance_counts,
                    output_field=IntegerField(),
                ),
                Value(0),
                output_field=IntegerField(),
            ),
        )
        .filter(
            status__in=[
                Task.Status.PENDING,
                Task.Status.ACTIVE,
            ],
            job__status__in=[
                Job.Status.PENDING,
                Job.Status.ACTIVE,
            ],
            job__owner=worker.owner,
            job__owner__is_active=True,
            occupied_slots__lt=F("job__replication_factor"),
            has_worker_instance=False,
        )
        .filter(Q(has_golden_reference=False) | Q(has_pending_golden_assignment=True))
        .order_by("created_at", "id")
        .values_list("id", flat=True)
    )

    for task_id in candidate_task_ids.iterator(chunk_size=100):
        task = (
            Task.objects.select_for_update(
                of=("self",),
                skip_locked=True,
            )
            .select_related("job")
            .filter(pk=task_id)
            .first()
        )

        if task is None:
            continue

        # Do not issue more leases after the attempt limit.
        if task.attempt_count >= settings.TRUSTGRID_MAX_TASK_ATTEMPTS:
            settle_task_after_attempt_loss(task, now)
            continue

        replication_factor = task.job.replication_factor

        slot_counts = TaskInstance.objects.filter(
            task=task,
        ).aggregate(
            occupied_slots=Count(
                "id",
                filter=Q(
                    status__in=[
                        TaskInstance.Status.LEASED,
                        TaskInstance.Status.RUNNING,
                        TaskInstance.Status.SUBMITTED,
                        TaskInstance.Status.VALID,
                    ],
                ),
            ),
            worker_assignments=Count(
                "id",
                filter=Q(worker=worker),
            ),
        )

        if slot_counts["occupied_slots"] >= replication_factor:
            continue

        if slot_counts["worker_assignments"] > 0:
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
    GoldenTaskAssignment.objects.filter(
        golden_task__task=selected_task,
        worker=worker,
        status=GoldenTaskAssignment.Status.PENDING,
    ).update(
        task_instance=instance,
        status=GoldenTaskAssignment.Status.LEASED,
        updated_at=now,
    )

    selected_task.attempt_count += 1
    selected_task.status = Task.Status.ACTIVE
    selected_task.save(update_fields=["attempt_count", "status", "updated_at"])

    if selected_task.job.status == Job.Status.PENDING:
        Job.objects.filter(
            pk=selected_task.job_id,
            status=Job.Status.PENDING,
        ).update(
            status=Job.Status.ACTIVE,
            updated_at=now,
        )

    touch_worker_if_due(worker=worker, now=now)

    return instance, nonce


@transaction.atomic
def submit_task_result(*, worker, instance_id, nonce, result):
    """
    Store a worker result and evaluate the task's replication quorum.

    Returns (instance, error_code).
    """

    worker = (
        Worker.objects.select_for_update(of=("self",))
        .filter(
            pk=worker.pk,
            status=Worker.Status.ACTIVE,
            owner__is_active=True,
        )
        .first()
    )

    if worker is None:
        return None, "worker_inactive"

    instance = (
        TaskInstance.objects.select_for_update(of=("self",))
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

        expire_golden_assignment(instance, now)

        task = Task.objects.select_for_update().get(pk=instance.task_id)
        settle_task_after_attempt_loss(task, now)

        return instance, "expired"

    if not secrets.compare_digest(instance.nonce_hash, hash_nonce(nonce)):
        return None, "invalid_nonce"

    # Lock the task so concurrent submissions for different replicas
    # cannot evaluate the same task simultaneously.
    task = (
        Task.objects.select_for_update(of=("self",)).select_related("job").get(pk=instance.task_id)
    )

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
    complete_golden_assignment(instance, now)

    # Verify golden-task results against the coordinator-only reference.
    golden_assignment = get_golden_assignment(instance)

    if (
        golden_assignment is not None
        and golden_assignment.golden_task.is_active
        and not results_agree(
            result,
            golden_assignment.golden_task.reference_result,
        )
    ):
        instance.status = TaskInstance.Status.INVALID
        instance.save(update_fields=["status", "updated_at"])

        record_golden_task_failure(
            worker=instance.worker,
            task_instance=instance,
        )

        # A single-replica golden task can be retried immediately.
        # For replicated tasks, exclude this result and let the remaining
        # submitted replicas proceed through normal quorum validation.
        if task.job.replication_factor == 1:
            settle_task_after_attempt_loss(task, now)

            touch_worker_if_due(worker=worker, now=now)

            instance.refresh_from_db()
            return instance, None

    replication_factor = task.job.replication_factor

    # Single-replica jobs retain the original immediate-acceptance behavior.
    if replication_factor == 1:
        instance.status = TaskInstance.Status.VALID
        instance.save(update_fields=["status", "updated_at"])

        validation, _ = TaskValidation.objects.update_or_create(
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

        award_task_reward(
            task_instance=instance,
            validation=validation,
        )

        record_task_outcome(
            worker=instance.worker,
            task_instance=instance,
            accepted=True,
            validation=validation,
        )
        transition_task_to_terminal(
            task=task,
            status=Task.Status.COMPLETE,
            now=now,
        )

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

            validation, _ = TaskValidation.objects.update_or_create(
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
                    award_task_reward(
                        task_instance=submitted_instance,
                        validation=validation,
                    )

                    record_task_outcome(
                        worker=submitted_instance.worker,
                        task_instance=submitted_instance,
                        accepted=True,
                        validation=validation,
                    )

                elif worker_id in dissenting_ids:
                    record_task_outcome(
                        worker=submitted_instance.worker,
                        task_instance=submitted_instance,
                        accepted=False,
                        validation=validation,
                    )

            transition_task_to_terminal(
                task=task,
                status=Task.Status.COMPLETE,
                now=now,
            )

        elif len(submitted_instances) >= replication_factor:
            # The requested replicas disagree. Invalidate these results
            # and allow fresh workers to retry while attempts remain.
            all_worker_ids = sorted(str(item.worker_id) for item in submitted_instances)

            for submitted_instance in submitted_instances:
                submitted_instance.status = TaskInstance.Status.INVALID
                submitted_instance.save(update_fields=["status", "updated_at"])

            attempts_exhausted = task.attempt_count >= settings.TRUSTGRID_MAX_TASK_ATTEMPTS

            TaskValidation.objects.update_or_create(
                task=task,
                defaults={
                    "status": (
                        TaskValidation.Status.DISPUTED
                        if attempts_exhausted
                        else TaskValidation.Status.PENDING
                    ),
                    "platform_class": None,
                    "accepted_result": None,
                    "agreeing_worker_ids": [],
                    "dissenting_worker_ids": all_worker_ids,
                    "evaluated_at": now,
                },
            )

            if attempts_exhausted:
                transition_task_to_terminal(
                    task=task,
                    status=Task.Status.FAILED,
                    now=now,
                )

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
    # Re-evaluate task availability after every replicated submission.
    # This requeues tasks with no remaining useful attempts and fails
    # tasks when their maximum attempt count has been exhausted.
    settle_task_after_attempt_loss(task, now)

    return instance, None


@transaction.atomic
def recover_offline_worker_tasks(now=None):
    """
    Expire a bounded batch of active task leases belonging to offline workers.

    Lock workers before their task instances so heartbeat and recovery
    serialize on the worker row.

    Return unfinished tasks to PENDING only when no other active
    or submitted attempt remains.
    """
    now = now or timezone.now()

    batch_size = max(1, settings.TRUSTGRID_EXPIRY_BATCH_SIZE)

    # Identify a bounded batch without acquiring lease locks yet.
    candidate_instance_ids = list(
        TaskInstance.objects.filter(
            worker__status=Worker.Status.OFFLINE,
            status__in=[
                TaskInstance.Status.LEASED,
                TaskInstance.Status.RUNNING,
            ],
        )
        .order_by("id")
        .values_list("id", flat=True)[:batch_size]
    )

    if not candidate_instance_ids:
        return 0

    # Lock the corresponding workers in deterministic order.
    candidate_worker_ids = set(
        TaskInstance.objects.filter(
            pk__in=candidate_instance_ids,
        ).values_list("worker_id", flat=True)
    )

    locked_worker_ids = list(
        Worker.objects.select_for_update(of=("self",))
        .filter(
            pk__in=candidate_worker_ids,
            status=Worker.Status.OFFLINE,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )

    if not locked_worker_ids:
        return 0

    # Recheck worker status after obtaining worker locks, then lock leases.
    offline_instances = list(
        TaskInstance.objects.select_for_update(of=("self",))
        .filter(
            pk__in=candidate_instance_ids,
            worker_id__in=locked_worker_ids,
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

        expire_golden_assignment(instance, now)

        affected_task_ids.add(instance.task_id)

    # Lock affected tasks in deterministic order after locking leases.
    for task_id in sorted(affected_task_ids):
        task = Task.objects.select_for_update().filter(pk=task_id).first()

        if task is not None:
            settle_task_after_attempt_loss(task, now)

    return len(offline_instances)
