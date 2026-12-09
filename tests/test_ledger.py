import pytest
from django.utils import timezone

from jobs.models import Job, Task
from ledger.models import CreditTransaction
from ledger.services import award_task_reward, get_worker_credit_balance
from scheduler.models import TaskInstance
from validation.models import TaskValidation


@pytest.fixture
def valid_execution(tg_owner, tg_worker):
    worker, _ = tg_worker

    job = Job.objects.create(
        owner=tg_owner,
        name="Ledger Test Job",
        task_count=1,
    )

    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [2, 3]},
        status=Task.Status.COMPLETE,
    )

    instance = TaskInstance.objects.create(
        task=task,
        worker=worker,
        status=TaskInstance.Status.VALID,
        nonce_hash="a" * 64,
        lease_expires_at=timezone.now(),
        result_payload={"value": 5},
    )

    TaskValidation.objects.create(
        task=task,
        status=TaskValidation.Status.ACCEPTED,
        platform_class=worker.platform_class,
        accepted_result={"value": 5},
        agreeing_worker_ids=[str(worker.pk)],
        dissenting_worker_ids=[],
        evaluated_at=timezone.now(),
    )

    return worker, task, instance


@pytest.mark.django_db
def test_valid_worker_receives_task_reward(valid_execution):
    worker, task, instance = valid_execution

    entry, created = award_task_reward(task_instance=instance)

    assert created is True
    assert entry.worker_id == worker.id
    assert entry.task_id == task.id
    assert entry.task_instance_id == instance.id
    assert entry.amount == 10
    assert entry.transaction_type == CreditTransaction.TransactionType.TASK_REWARD


@pytest.mark.django_db
def test_duplicate_reward_is_not_created(valid_execution):
    _, _, instance = valid_execution

    first, first_created = award_task_reward(task_instance=instance)
    second, second_created = award_task_reward(task_instance=instance)

    assert first_created is True
    assert second_created is False
    assert first.id == second.id
    assert CreditTransaction.objects.count() == 1


@pytest.mark.django_db
def test_invalid_execution_cannot_receive_reward(valid_execution):
    _, _, instance = valid_execution

    instance.status = TaskInstance.Status.INVALID
    instance.save(update_fields=["status"])

    with pytest.raises(ValueError, match="Only valid task executions"):
        award_task_reward(task_instance=instance)

    assert CreditTransaction.objects.count() == 0


@pytest.mark.django_db
def test_worker_without_accepted_validation_cannot_receive_reward(
    valid_execution,
):
    _, task, instance = valid_execution

    TaskValidation.objects.filter(task=task).update(
        status=TaskValidation.Status.DISPUTED,
    )

    with pytest.raises(ValueError, match="accepted validation"):
        award_task_reward(task_instance=instance)

    assert CreditTransaction.objects.count() == 0


@pytest.mark.django_db
def test_worker_not_in_agreeing_list_cannot_receive_reward(
    valid_execution,
):
    _, task, instance = valid_execution

    TaskValidation.objects.filter(task=task).update(
        agreeing_worker_ids=["999999"],
    )

    with pytest.raises(ValueError, match="agreeing validation participant"):
        award_task_reward(task_instance=instance)

    assert CreditTransaction.objects.count() == 0


@pytest.mark.django_db
def test_worker_credit_balance(valid_execution):
    worker, _, instance = valid_execution

    assert get_worker_credit_balance(worker) == 0

    award_task_reward(task_instance=instance)

    assert get_worker_credit_balance(worker) == 10


@pytest.mark.django_db
def test_custom_reward_amount(valid_execution):
    worker, _, instance = valid_execution

    award_task_reward(
        task_instance=instance,
        amount=25,
    )

    assert get_worker_credit_balance(worker) == 25


@pytest.mark.django_db
@pytest.mark.parametrize("amount", [0, -1, True, 1.5, "10"])
def test_invalid_reward_amount_is_rejected(valid_execution, amount):
    _, _, instance = valid_execution

    with pytest.raises(ValueError, match="positive integer"):
        award_task_reward(
            task_instance=instance,
            amount=amount,
        )

    assert CreditTransaction.objects.count() == 0
