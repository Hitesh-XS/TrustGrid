
from django.db import models
from django.db.models import Q


class TaskInstance(models.Model):
    class Status(models.TextChoices):
        LEASED = "leased", "Leased"
        RUNNING = "running", "Running"
        SUBMITTED = "submitted", "Submitted"
        VALID = "valid", "Valid"
        INVALID = "invalid", "Invalid"
        EXPIRED = "expired", "Expired"
        ABANDONED = "abandoned", "Abandoned"

    task = models.ForeignKey(
        "jobs.Task",
        on_delete=models.CASCADE,
        related_name="instances",
    )
    worker = models.ForeignKey(
        "accounts.Worker",
        on_delete=models.PROTECT,
        related_name="task_instances",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.LEASED,
    )
    nonce_hash = models.CharField(max_length=64)
    lease_expires_at = models.DateTimeField()
    result_payload = models.JSONField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["task"],
                condition=Q(status__in=["leased", "running"]),
                name="one_active_instance_per_task",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "lease_expires_at"]),
            models.Index(fields=["worker", "status"]),
        ]

    def __str__(self):
        return f"TaskInstance {self.pk} ({self.status})"
