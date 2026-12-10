
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from accounts.models import Worker


def mark_stale_workers(now=None):
    """
    Mark active workers offline when their last heartbeat is too old.

    Workers that have never sent a heartbeat are checked using created_at.
    """
    now = now or timezone.now()
    stale_seconds = settings.TRUSTGRID_WORKER_STALE_SECONDS
    cutoff = now - timedelta(seconds=stale_seconds)

    stale_workers = Worker.objects.filter(
        status=Worker.Status.ACTIVE,
    ).filter(
        Q(last_seen_at__lt=cutoff)
        | Q(last_seen_at__isnull=True, created_at__lt=cutoff)
    )

    return stale_workers.update(
        status=Worker.Status.OFFLINE,
        updated_at=now,
    )
