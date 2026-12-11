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
