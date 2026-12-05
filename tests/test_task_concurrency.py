
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import close_old_connections

from accounts.services import create_worker
from jobs.models import Job, Task
from scheduler.services import lease_next_task


@pytest.mark.django_db(transaction=True)
def test_two_workers_claim_different_tasks(tg_owner):
    job = Job.objects.create(
        owner=tg_owner,
        name="Concurrency Test Job",
        task_count=2,
    )

    Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"value": 1},
    )
    Task.objects.create(
        job=job,
        sequence=1,
        input_payload={"value": 2},
    )

    worker_one, _ = create_worker(tg_owner, "Concurrent Worker One")
    worker_two, _ = create_worker(tg_owner, "Concurrent Worker Two")

    def claim(worker_id):
        close_old_connections()
        try:
            from accounts.models import Worker

            worker = Worker.objects.get(pk=worker_id)
            leased = lease_next_task(worker)
            return leased[0].task_id if leased else None
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(claim, worker_one.id),
            executor.submit(claim, worker_two.id),
        ]
        claimed_task_ids = [future.result() for future in futures]

    assert None not in claimed_task_ids
    assert len(set(claimed_task_ids)) == 2
