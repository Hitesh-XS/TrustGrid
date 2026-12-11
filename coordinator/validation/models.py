from django.db import models


class TaskValidation(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DISPUTED = "disputed", "Disputed"

    task = models.OneToOneField(
        "jobs.Task",
        on_delete=models.CASCADE,
        related_name="validation",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    platform_class = models.CharField(
        max_length=50,
        null=True,
        blank=True,
    )

    accepted_result = models.JSONField(
        null=True,
        blank=True,
    )

    agreeing_worker_ids = models.JSONField(
        default=list,
        blank=True,
    )

    dissenting_worker_ids = models.JSONField(
        default=list,
        blank=True,
    )

    evaluated_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Validation for task {self.task_id}: {self.status}"


class GoldenTask(models.Model):
    """
    Trusted reference result for a task used to evaluate worker correctness.

    The reference result is coordinator-only and must never be included
    in worker lease responses.
    """

    task = models.OneToOneField(
        "jobs.Task",
        on_delete=models.CASCADE,
        related_name="golden_reference",
    )

    task_type = models.CharField(max_length=100)

    reference_result = models.JSONField()

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Golden reference for task {self.task_id}"


class GoldenTaskAssignment(models.Model):
    """
    Internal record assigning a golden task to a specific worker.

    This model is coordinator-only. Assignment information and
    golden reference results must never be exposed through worker APIs.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        LEASED = "leased", "Leased"
        COMPLETED = "completed", "Completed"
        EXPIRED = "expired", "Expired"

    golden_task = models.ForeignKey(
        GoldenTask,
        on_delete=models.CASCADE,
        related_name="assignments",
    )

    worker = models.ForeignKey(
        "accounts.Worker",
        on_delete=models.PROTECT,
        related_name="golden_task_assignments",
    )

    task_instance = models.OneToOneField(
        "scheduler.TaskInstance",
        on_delete=models.PROTECT,
        related_name="golden_assignment",
        null=True,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    assigned_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-assigned_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["golden_task", "worker"],
                name="unique_golden_task_worker_assignment",
            ),
        ]
        indexes = [
            models.Index(fields=["worker", "status"]),
            models.Index(fields=["golden_task", "status"]),
        ]

    def __str__(self):
        return (
            f"Golden task {self.golden_task_id} assigned to worker {self.worker_id}: {self.status}"
        )
