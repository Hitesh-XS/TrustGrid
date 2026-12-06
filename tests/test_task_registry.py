
import pytest

from worker.tasks import create_default_registry
from worker.tasks.registry import TaskRegistry


def test_default_registry_contains_builtin_tasks():
    registry = create_default_registry()

    assert registry.list_tasks() == [
        "math.add",
        "math.multiply",
        "text.word_count",
    ]


def test_add_numbers():
    registry = create_default_registry()

    result = registry.execute(
        "math.add",
        {"numbers": [10, 20, 30]},
    )

    assert result == {"result": 60}


def test_multiply_numbers():
    registry = create_default_registry()

    result = registry.execute(
        "math.multiply",
        {"numbers": [2, 3, 4]},
    )

    assert result == {"result": 24}


def test_word_count():
    registry = create_default_registry()

    result = registry.execute(
        "text.word_count",
        {"text": "TrustGrid distributes trusted tasks"},
    )

    assert result == {
        "word_count": 4,
        "character_count": 38,
    }


def test_unknown_task_is_rejected():
    registry = create_default_registry()

    with pytest.raises(ValueError, match="Unsupported task type"):
        registry.execute(
            "unknown.task",
            {},
        )


def test_duplicate_registration_is_rejected():
    registry = TaskRegistry()

    registry.register("math.add", lambda payload: {"result": 1})

    with pytest.raises(ValueError, match="already registered"):
        registry.register("math.add", lambda payload: {"result": 2})


def test_empty_task_name_is_rejected():
    registry = TaskRegistry()

    with pytest.raises(ValueError, match="cannot be empty"):
        registry.register("   ", lambda payload: {})


def test_invalid_payload_is_rejected():
    registry = create_default_registry()

    with pytest.raises(TypeError, match="must be a dictionary"):
        registry.execute("math.add", [])  # type: ignore[arg-type]


def test_builtin_math_rejects_invalid_numbers():
    registry = create_default_registry()

    with pytest.raises(ValueError, match="integers or floats"):
        registry.execute(
            "math.add",
            {"numbers": [1, "two", 3]},
        )


def test_builtin_math_rejects_booleans():
    registry = create_default_registry()

    with pytest.raises(ValueError, match="integers or floats"):
        registry.execute(
            "math.add",
            {"numbers": [1, True, 3]},
        )


def test_builtin_math_rejects_empty_list():
    registry = create_default_registry()

    with pytest.raises(ValueError, match="non-empty list"):
        registry.execute(
            "math.add",
            {"numbers": []},
        )


def test_builtin_multiply_handles_negative_numbers():
    registry = create_default_registry()

    result = registry.execute(
        "math.multiply",
        {"numbers": [-2, 3, 4]},
    )

    assert result == {"result": -24}


def test_word_count_rejects_non_string():
    registry = create_default_registry()

    with pytest.raises(ValueError, match="must be a string"):
        registry.execute(
            "text.word_count",
            {"text": 123},
        )


def test_registered_task_must_return_dictionary():
    registry = TaskRegistry()
    registry.register("test.invalid", lambda payload: "not a dictionary")

    with pytest.raises(TypeError, match="must return a dictionary"):
        registry.execute("test.invalid", {})
