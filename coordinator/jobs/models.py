from django.db import models


class Job(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    owner = models.ForeignKey(
        "accounts.Owner",
        on_delete=models.CASCADE,
        related_name="jobs",
    )
    name = models.CharField(max_length=150)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    metadata = models.JSONField(default=dict, blank=True)
    task_count = models.PositiveIntegerField(default=0)
    terminal_task_count = models.PositiveIntegerField(default=0)
    failed_task_count = models.PositiveIntegerField(default=0)
    replication_factor = models.PositiveSmallIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["owner", "status"]),
            models.Index(fields=["created_at"]),
        ]

    def __str__(self):
        return f"{self.name} ({self.status})"


class Task(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        related_name="tasks",
    )
    sequence = models.PositiveIntegerField()
    attempt_count = models.PositiveIntegerField(default=0)
    input_payload = models.JSONField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["job", "sequence"],
                name="unique_task_sequence_per_job",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "created_at"]),
        ]

    def __str__(self):
        return f"Job {self.job_id} / Task {self.sequence}"
