
from django.db import models
from django.db.models import Q


class CreditTransaction(models.Model):
    class TransactionType(models.TextChoices):
        TASK_REWARD = "task_reward", "Task Reward"

    worker = models.ForeignKey(
        "accounts.Worker",
        on_delete=models.PROTECT,
        related_name="credit_transactions",
    )

    task = models.ForeignKey(
        "jobs.Task",
        on_delete=models.PROTECT,
        related_name="credit_transactions",
    )

    task_instance = models.OneToOneField(
        "scheduler.TaskInstance",
        on_delete=models.PROTECT,
        related_name="credit_transaction",
    )

    transaction_type = models.CharField(
        max_length=30,
        choices=TransactionType.choices,
        default=TransactionType.TASK_REWARD,
    )

    amount = models.PositiveIntegerField()

    description = models.CharField(
        max_length=255,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["task", "worker"],
                name="unique_task_reward_per_worker",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="credit_transaction_amount_positive",
            ),
        ]
        indexes = [
            models.Index(fields=["worker", "created_at"]),
            models.Index(fields=["task", "transaction_type"]),
        ]

    def __str__(self):
        return (
            f"{self.amount} credits for worker "
            f"{self.worker_id}, task {self.task_id}"
        )
