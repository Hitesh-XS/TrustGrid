from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from scheduler.models import TaskInstance
from validation.models import TaskValidation

from .models import CreditTransaction


@transaction.atomic
def award_task_reward(*, task_instance, amount=None, validation=None):
    """
    Award credits to a worker whose task execution was validated.

    Returns:
        (transaction, created)
    """
    if amount is None:
        amount = getattr(settings, "TRUSTGRID_TASK_REWARD_CREDITS", 10)

    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ValueError("Reward amount must be a positive integer.")

    if task_instance.status != TaskInstance.Status.VALID:
        raise ValueError("Only valid task executions can earn credits.")

    if validation is None:
        validation = TaskValidation.objects.filter(
            task_id=task_instance.task_id,
            status=TaskValidation.Status.ACCEPTED,
        ).first()

    if validation is None or validation.status != TaskValidation.Status.ACCEPTED:
        raise ValueError("Task does not have accepted validation.")

    if validation.task_id != task_instance.task_id:
        raise ValueError("Validation belongs to another task.")

    if str(task_instance.worker_id) not in validation.agreeing_worker_ids:
        raise ValueError("Worker is not an agreeing validation participant.")

    entry, created = CreditTransaction.objects.get_or_create(
        task_id=task_instance.task_id,
        worker_id=task_instance.worker_id,
        defaults={
            "task_instance": task_instance,
            "transaction_type": CreditTransaction.TransactionType.TASK_REWARD,
            "amount": amount,
            "description": f"Reward for completing task {task_instance.task_id}",
        },
    )

    return entry, created


def get_worker_credit_balance(worker):
    """Return the worker's total earned credits."""
    total = CreditTransaction.objects.filter(worker=worker).aggregate(total=Sum("amount"))["total"]

    return total or 0
