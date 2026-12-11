
import pytest

from jobs.models import Task
from jobs.services import create_job
from validation.golden import register_golden_task
from validation.models import GoldenTask


@pytest.fixture
def golden_task(tg_owner):
    job = create_job(
        owner=tg_owner,
        name="Golden Task Test",
        metadata={},
        task_payloads=[
            {
                "task_type": "math.add",
                "numbers": [10, 20],
            }
        ],
    )
    return job.tasks.get(sequence=0)


@pytest.mark.django_db
def test_register_golden_task(golden_task):
    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    assert golden.task == golden_task
    assert golden.task_type == "math.add"
    assert golden.reference_result == {"result": 30}
    assert golden.is_active is True


@pytest.mark.django_db
def test_golden_reference_is_stored_separately_from_task_input(golden_task):
    original_input = golden_task.input_payload.copy()

    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    golden_task.refresh_from_db()

    assert golden_task.input_payload == original_input
    assert "reference_result" not in golden_task.input_payload
    assert golden.reference_result == {"result": 30}


@pytest.mark.django_db
def test_golden_task_type_is_normalized(golden_task):
    golden_task.input_payload["task_type"] = " MATH.ADD "
    golden_task.save(update_fields=["input_payload"])

    golden = register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    assert golden.task_type == "math.add"


@pytest.mark.django_db
def test_golden_task_rejects_non_dictionary_reference(golden_task):
    with pytest.raises(ValueError, match="dictionary"):
        register_golden_task(
            task=golden_task,
            reference_result=[30],
        )

    assert GoldenTask.objects.count() == 0


@pytest.mark.django_db
def test_golden_task_rejects_missing_task_type(golden_task):
    golden_task.input_payload = {"numbers": [10, 20]}
    golden_task.save(update_fields=["input_payload"])

    with pytest.raises(ValueError, match="task_type"):
        register_golden_task(
            task=golden_task,
            reference_result={"result": 30},
        )


@pytest.mark.django_db
def test_golden_task_rejects_non_finite_reference(golden_task):
    with pytest.raises(ValueError, match="valid JSON"):
        register_golden_task(
            task=golden_task,
            reference_result={"result": float("nan")},
        )


@pytest.mark.django_db
def test_golden_task_rejects_task_that_has_already_been_leased(golden_task):
    golden_task.attempt_count = 1
    golden_task.status = Task.Status.ACTIVE
    golden_task.save(update_fields=["attempt_count", "status"])

    with pytest.raises(ValueError, match="before leasing"):
        register_golden_task(
            task=golden_task,
            reference_result={"result": 30},
        )

    assert GoldenTask.objects.count() == 0


@pytest.mark.django_db
def test_golden_task_rejects_duplicate_registration(golden_task):
    register_golden_task(
        task=golden_task,
        reference_result={"result": 30},
    )

    with pytest.raises(Exception):
        register_golden_task(
            task=golden_task,
            reference_result={"result": 30},
        )

    assert GoldenTask.objects.count() == 1
