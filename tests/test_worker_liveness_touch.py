
from datetime import timedelta

import pytest
from django.utils import timezone

from scheduler.services import touch_worker_if_due


@pytest.mark.django_db
def test_touch_updates_worker_without_previous_heartbeat(tg_worker):
    worker, _ = tg_worker
    now = timezone.now()

    touch_worker_if_due(worker=worker, now=now)

    worker.refresh_from_db()
    assert worker.last_seen_at == now


@pytest.mark.django_db
def test_touch_skips_recent_worker(tg_worker):
    worker, _ = tg_worker
    now = timezone.now()

    previous = now - timedelta(seconds=5)
    worker.last_seen_at = previous
    worker.save(update_fields=["last_seen_at"])

    touch_worker_if_due(worker=worker, now=now)

    worker.refresh_from_db()
    assert worker.last_seen_at == previous


@pytest.mark.django_db
def test_touch_updates_worker_after_throttle_window(tg_worker):
    worker, _ = tg_worker
    now = timezone.now()

    previous = now - timedelta(seconds=20)
    worker.last_seen_at = previous
    worker.save(update_fields=["last_seen_at"])

    touch_worker_if_due(worker=worker, now=now)

    worker.refresh_from_db()
    assert worker.last_seen_at == now


@pytest.mark.django_db
def test_touch_updates_worker_at_exact_throttle_boundary(tg_worker):
    worker, _ = tg_worker
    now = timezone.now()

    previous = now - timedelta(seconds=15)
    worker.last_seen_at = previous
    worker.save(update_fields=["last_seen_at"])

    touch_worker_if_due(worker=worker, now=now)

    worker.refresh_from_db()
    assert worker.last_seen_at == now
