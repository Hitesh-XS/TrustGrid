"""Trusted, locally registered worker task implementations."""

from worker.tasks.builtins import create_default_registry
from worker.tasks.registry import TaskRegistry

__all__ = [
    "TaskRegistry",
    "create_default_registry",
]
