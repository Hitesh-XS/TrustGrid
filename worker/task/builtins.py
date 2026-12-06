
from typing import Any

from worker.tasks.registry import TaskRegistry


def add_numbers(payload: dict[str, Any]) -> dict[str, Any]:
    numbers = payload.get("numbers")

    if not isinstance(numbers, list) or not numbers:
        raise ValueError("'numbers' must be a non-empty list.")

    if any(
        isinstance(number, bool) or not isinstance(number, (int, float))
        for number in numbers
    ):
        raise ValueError("All numbers must be integers or floats.")

    return {
        "result": sum(numbers),
    }


def multiply_numbers(payload: dict[str, Any]) -> dict[str, Any]:
    numbers = payload.get("numbers")

    if not isinstance(numbers, list) or not numbers:
        raise ValueError("'numbers' must be a non-empty list.")

    if any(
        isinstance(number, bool) or not isinstance(number, (int, float))
        for number in numbers
    ):
        raise ValueError("All numbers must be integers or floats.")

    result = 1

    for number in numbers:
        result *= number

    return {
        "result": result,
    }


def count_words(payload: dict[str, Any]) -> dict[str, Any]:
    text = payload.get("text")

    if not isinstance(text, str):
        raise ValueError("'text' must be a string.")

    words = text.split()

    return {
        "word_count": len(words),
        "character_count": len(text),
    }


def create_default_registry() -> TaskRegistry:
    registry = TaskRegistry()

    registry.register("math.add", add_numbers)
    registry.register("math.multiply", multiply_numbers)
    registry.register("text.word_count", count_words)

    return registry
