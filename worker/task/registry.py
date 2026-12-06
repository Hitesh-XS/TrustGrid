
from collections.abc import Callable
from typing import Any


TaskFunction = Callable[[dict[str, Any]], dict[str, Any]]


class TaskRegistry:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskFunction] = {}

    def register(
        self,
        task_type: str,
        function: TaskFunction,
    ) -> None:
        normalized_type = task_type.strip().lower()

        if not normalized_type:
            raise ValueError("Task type cannot be empty.")

        if normalized_type in self._tasks:
            raise ValueError(
                f"Task type '{normalized_type}' is already registered."
            )

        if not callable(function):
            raise TypeError("Task implementation must be callable.")

        self._tasks[normalized_type] = function

    def get(self, task_type: str) -> TaskFunction:
        normalized_type = task_type.strip().lower()

        try:
            return self._tasks[normalized_type]
        except KeyError as exc:
            raise ValueError(
                f"Unsupported task type: '{task_type}'."
            ) from exc

    def execute(
        self,
        task_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise TypeError("Task payload must be a dictionary.")

        function = self.get(task_type)
        result = function(payload)

        if not isinstance(result, dict):
            raise TypeError(
                "Task implementation must return a dictionary."
            )

        return result

    def list_tasks(self) -> list[str]:
        return sorted(self._tasks.keys())
