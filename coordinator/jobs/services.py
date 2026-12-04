
from django.db import transaction

from .models import Job, Task


@transaction.atomic
def create_job(*, owner, name, metadata, task_payloads):
    job = Job.objects.create(
        owner=owner,
        name=name,
        metadata=metadata,
        task_count=len(task_payloads),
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
