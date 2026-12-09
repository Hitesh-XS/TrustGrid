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


class ReputationEvent(models.Model):
    class Outcome(models.TextChoices):
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    worker = models.ForeignKey(
        "accounts.Worker",
        on_delete=models.PROTECT,
        related_name="reputation_events",
    )
    task_instance = models.OneToOneField(
        "scheduler.TaskInstance",
        on_delete=models.PROTECT,
        related_name="reputation_event",
    )
    outcome = models.CharField(
        max_length=20,
        choices=Outcome.choices,
    )
    score_delta = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return (
            f"Worker {self.worker_id}: "
            f"{self.outcome} ({self.score_delta:+d})"
        )
