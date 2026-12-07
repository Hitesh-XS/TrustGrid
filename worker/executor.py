
from dataclasses import dataclass
from typing import Any

from worker.tasks import TaskRegistry, create_default_registry


@dataclass(frozen=True, slots=True)
class ExecutionOutcome:
    instance_id: int
    nonce: str
    result: dict[str, Any]


class TaskExecutor:
    def __init__(
        self,
        registry: TaskRegistry | None = None,
    ) -> None:
        self.registry = registry or create_default_registry()

    def execute(self, lease: dict[str, Any]) -> ExecutionOutcome:
        if not isinstance(lease, dict):
            raise TypeError("Lease must be a dictionary.")

        instance_id = lease.get("instance_id")
        nonce = lease.get("nonce")
        task_input = lease.get("input")

        if (
            isinstance(instance_id, bool)
            or not isinstance(instance_id, int)
            or instance_id <= 0
        ):
            raise ValueError("Lease must contain a valid instance_id.")

        if not isinstance(nonce, str) or not nonce.strip():
            raise ValueError("Lease must contain a valid nonce.")

        if not isinstance(task_input, dict):
            raise ValueError("Lease input must be a dictionary.")

        task_type = task_input.get("task_type")

        if not isinstance(task_type, str) or not task_type.strip():
            raise ValueError("Task input must contain a valid task_type.")

        # Do not modify the original lease payload.
        payload = {
            key: value
            for key, value in task_input.items()
            if key != "task_type"
        }

        result = self.registry.execute(task_type, payload)

        return ExecutionOutcome(
            instance_id=instance_id,
            nonce=nonce,
            result=result,
        )
