from datetime import timedelta

import pytest
from accounts.liveness import mark_stale_workers
from accounts.models import Worker
from django.test import override_settings
from django.utils import timezone


@pytest.mark.django_db
@override_settings(TRUSTGRID_WORKER_STALE_SECONDS=60)
def test_fresh_worker_remains_active(tg_worker):
    worker, _ = tg_worker
    now = timezone.now()

    worker.last_seen_at = now - timedelta(seconds=30)
    worker.save(update_fields=["last_seen_at"])

    count = mark_stale_workers(now=now)

    worker.refresh_from_db()

    assert count == 0
    assert worker.status == Worker.Status.ACTIVE


@pytest.mark.django_db
@override_settings(TRUSTGRID_WORKER_STALE_SECONDS=60)
def test_stale_worker_becomes_offline(tg_worker):
    worker, _ = tg_worker
    now = timezone.now()

    worker.last_seen_at = now - timedelta(seconds=120)
    worker.save(update_fields=["last_seen_at"])

    count = mark_stale_workers(now=now)

    worker.refresh_from_db()

    assert count == 1
    assert worker.status == Worker.Status.OFFLINE


@pytest.mark.django_db
@override_settings(TRUSTGRID_WORKER_STALE_SECONDS=60)
def test_worker_without_heartbeat_becomes_offline(tg_worker):
    worker, _ = tg_worker
    now = timezone.now()

    Worker.objects.filter(pk=worker.pk).update(
        last_seen_at=None,
        created_at=now - timedelta(seconds=120),
    )

    count = mark_stale_workers(now=now)

    worker.refresh_from_db()

    assert count == 1
    assert worker.status == Worker.Status.OFFLINE


@pytest.mark.django_db
@override_settings(TRUSTGRID_WORKER_STALE_SECONDS=60)
@pytest.mark.parametrize(
    "worker_status",
    [Worker.Status.SUSPENDED, Worker.Status.REVOKED],
)
def test_suspended_and_revoked_workers_remain_unchanged(
    tg_worker,
    worker_status,
):
    worker, _ = tg_worker
    now = timezone.now()

    Worker.objects.filter(pk=worker.pk).update(
        status=worker_status,
        last_seen_at=now - timedelta(seconds=120),
    )

    count = mark_stale_workers(now=now)

    worker.refresh_from_db()

    assert count == 0
    assert worker.status == worker_status


@pytest.mark.django_db
@override_settings(TRUSTGRID_WORKER_STALE_SECONDS=60)
def test_service_returns_number_of_workers_marked_offline(
    tg_owner,
):
    now = timezone.now()

    for index in range(3):
        worker = Worker.objects.create(
            owner=tg_owner,
            name=f"Stale Worker {index}",
            api_key_prefix=f"stale{index:03d}",
            api_key_hash="a" * 64,
            last_seen_at=now - timedelta(seconds=120),
        )

    count = mark_stale_workers(now=now)

    assert count == 3
    assert (
        Worker.objects.filter(
            status=Worker.Status.OFFLINE,
            name__startswith="Stale Worker",
        ).count()
        == 3
    )
