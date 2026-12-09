
from django.conf import settings
from django.db import models
from django.db.models import Q


class WorkerReputation(models.Model):
    worker = models.OneToOneField(
        "accounts.Worker",
        on_delete=models.CASCADE,
        related_name="reputation",
    )
    score = models.IntegerField(default=100)
    accepted_tasks = models.PositiveIntegerField(default=0)
    rejected_tasks = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(score__gte=0) & Q(score__lte=1000),
                name="worker_reputation_score_range",
            ),
        ]

    def __str__(self):
        return f"Worker {self.worker_id}: {self.score}"
