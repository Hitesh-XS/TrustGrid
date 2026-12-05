
import os
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlparse


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    coordinator_url: str
    api_key: str
    poll_interval_seconds: float = 2.0
    request_timeout_seconds: float = 10.0

    def __post_init__(self):
        parsed_url = urlparse(self.coordinator_url)

        if parsed_url.scheme not in ("http", "https"):
            raise ValueError("Coordinator URL must use HTTP or HTTPS.")

        if not parsed_url.netloc:
            raise ValueError("Coordinator URL must contain a hostname.")

        if not self.api_key.strip():
            raise ValueError("Worker API key cannot be empty.")

        if self.poll_interval_seconds <= 0:
            raise ValueError("Poll interval must be greater than zero.")

        if self.request_timeout_seconds <= 0:
            raise ValueError("Request timeout must be greater than zero.")

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
    ) -> "WorkerConfig":
        env = os.environ if environ is None else environ

        coordinator_url = env.get(
            "TRUSTGRID_COORDINATOR_URL",
            "http://127.0.0.1:8000",
        )

        api_key = env.get("TRUSTGRID_WORKER_API_KEY", "")

        if not api_key.strip():
            raise ValueError(
                "TRUSTGRID_WORKER_API_KEY environment variable is required."
            )

        try:
            poll_interval = float(
                env.get("TRUSTGRID_POLL_INTERVAL_SECONDS", "2")
            )
            request_timeout = float(
                env.get("TRUSTGRID_REQUEST_TIMEOUT_SECONDS", "10")
            )
        except ValueError as exc:
            raise ValueError(
                "Worker timing configuration must contain valid numbers."
            ) from exc

        return cls(
            coordinator_url=coordinator_url.rstrip("/"),
            api_key=api_key,
            poll_interval_seconds=poll_interval,
            request_timeout_seconds=request_timeout,
        )
