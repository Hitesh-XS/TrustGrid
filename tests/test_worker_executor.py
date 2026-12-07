
import pytest

from worker.executor import TaskExecutor
from worker.tasks import create_default_registry


@pytest.fixture
def executor():
    return TaskExecutor(create_default_registry())


def test_executor_runs_add_task(executor):
    lease = {
        "instance_id": 15,
        "nonce": "test-nonce",
        "input": {
            "task_type": "math.add",
            "numbers": [10, 20, 30],
        },
    }

    outcome = executor.execute(lease)

    assert outcome.instance_id == 15
    assert outcome.nonce == "test-nonce"
    assert outcome.result == {"result": 60}


def test_executor_runs_multiply_task(executor):
    lease = {
        "instance_id": 16,
        "nonce": "multiply-nonce",
        "input": {
            "task_type": "math.multiply",
            "numbers": [2, 3, 4],
        },
    }

    outcome = executor.execute(lease)

    assert outcome.result == {"result": 24}


def test_executor_runs_word_count_task(executor):
    lease = {
        "instance_id": 17,
        "nonce": "word-nonce",
        "input": {
            "task_type": "text.word_count",
            "text": "TrustGrid worker execution engine",
        },
    }

    outcome = executor.execute(lease)

    assert outcome.result == {
        "word_count": 4,
        "character_count": 34,
    }


def test_executor_rejects_non_dictionary_lease(executor):
    with pytest.raises(TypeError, match="Lease must be a dictionary"):
        executor.execute("not-a-lease")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "instance_id",
    [None, 0, -1, "15", True],
)
def test_executor_rejects_invalid_instance_id(executor, instance_id):
    lease = {
        "instance_id": instance_id,
        "nonce": "test-nonce",
        "input": {"task_type": "math.add", "numbers": [1, 2]},
    }

    with pytest.raises(ValueError, match="valid instance_id"):
        executor.execute(lease)


@pytest.mark.parametrize("nonce", [None, "", "   ", 123])
def test_executor_rejects_invalid_nonce(executor, nonce):
    lease = {
        "instance_id": 15,
        "nonce": nonce,
        "input": {"task_type": "math.add", "numbers": [1, 2]},
    }

    with pytest.raises(ValueError, match="valid nonce"):
        executor.execute(lease)


@pytest.mark.parametrize("task_input", [None, [], "invalid"])
def test_executor_rejects_invalid_input(executor, task_input):
    lease = {
        "instance_id": 15,
        "nonce": "test-nonce",
        "input": task_input,
    }

    with pytest.raises(ValueError, match="input must be a dictionary"):
        executor.execute(lease)


@pytest.mark.parametrize("task_type", [None, "", "   ", 123])
def test_executor_rejects_invalid_task_type(executor, task_type):
    lease = {
        "instance_id": 15,
        "nonce": "test-nonce",
        "input": {
            "task_type": task_type,
            "numbers": [1, 2],
        },
    }

    with pytest.raises(ValueError, match="valid task_type"):
        executor.execute(lease)


def test_executor_rejects_unregistered_task(executor):
    lease = {
        "instance_id": 15,
        "nonce": "test-nonce",
        "input": {
            "task_type": "system.execute",
            "command": "not allowed",
        },
    }

    with pytest.raises(ValueError, match="Unsupported task type"):
        executor.execute(lease)


def test_executor_does_not_modify_original_lease(executor):
    lease = {
        "instance_id": 15,
        "nonce": "test-nonce",
        "input": {
            "task_type": "math.add",
            "numbers": [5, 10],
        },
    }

    original_input = lease["input"].copy()

    executor.execute(lease)

    assert lease["input"] == original_input


def test_executor_rejects_invalid_builtin_payload(executor):
    lease = {
        "instance_id": 15,
        "nonce": "test-nonce",
        "input": {
            "task_type": "math.add",
            "numbers": ["one", "two"],
        },
    }

    with pytest.raises(ValueError, match="integers or floats"):
        executor.execute(lease)
