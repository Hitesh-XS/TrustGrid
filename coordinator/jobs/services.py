from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import Owner

from .models import Job, Task


@transaction.atomic
def create_job(
    *,
    owner,
    name,
    metadata,
    task_payloads,
    replication_factor=1,
):
    if owner is None or owner.pk is None:
        raise ValidationError("A saved owner is required.")

    locked_owner = Owner.objects.select_for_update().filter(pk=owner.pk, is_active=True).first()

    if locked_owner is None:
        raise ValidationError("Owner does not exist or is inactive.")

    if not isinstance(name, str) or not name.strip():
        raise ValidationError("Job name cannot be empty.")

    name = name.strip()

    if len(name) > 150:
        raise ValidationError("Job name cannot exceed 150 characters.")

    if not isinstance(metadata, dict):
        raise ValidationError("Metadata must be a JSON object.")

    if not isinstance(task_payloads, list) or not 1 <= len(task_payloads) <= 1000:
        raise ValidationError("A job must contain between 1 and 1000 tasks.")

    for index, payload in enumerate(task_payloads):
        if not isinstance(payload, dict):
            raise ValidationError(f"Task {index} input must be a JSON object.")

    if (
        isinstance(replication_factor, bool)
        or not isinstance(replication_factor, int)
        or not 1 <= replication_factor <= settings.TRUSTGRID_MAX_TASK_ATTEMPTS
    ):
        raise ValidationError(
            f"Replication factor must be between 1 and {settings.TRUSTGRID_MAX_TASK_ATTEMPTS}."
        )

    job = Job.objects.create(
        owner=locked_owner,
        name=name,
        metadata=metadata,
        task_count=len(task_payloads),
        replication_factor=replication_factor,
    )

    Task.objects.bulk_create(
        [
            Task(
                job=job,
                sequence=index,
                input_payload=payload,
            )
            for index, payload in enumerate(task_payloads)
        ]
    )

    return job
