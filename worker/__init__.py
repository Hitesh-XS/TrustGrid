
"""Independent TrustGrid worker agent."""

__version__ = "0.1.0"

from worker.executor import ExecutionOutcome, TaskExecutor

__all__ = [
    "ExecutionOutcome",
    "TaskExecutor",
    "__version__",
]
