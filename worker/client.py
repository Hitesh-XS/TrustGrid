from typing import Any

import httpx

from worker.config import WorkerConfig


class CoordinatorClient:
    def __init__(
        self,
        config: WorkerConfig,
        transport: httpx.BaseTransport | None = None,
    ):
        self.config = config
        self._client = httpx.Client(
            base_url=config.coordinator_url,
            timeout=config.request_timeout_seconds,
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            transport=transport,
        )

    def lease_task(self) -> dict[str, Any] | None:
        response = self._client.post("/api/worker/tasks/lease/")

        if response.status_code == 204:
            return None

        response.raise_for_status()
        return response.json()

    def heartbeat(self) -> dict[str, Any]:
        response = self._client.post("/api/worker/heartbeat/")
        response.raise_for_status()
        return response.json()

    def submit_result(
        self,
        instance_id: int,
        nonce: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        response = self._client.post(
            f"/api/worker/tasks/{instance_id}/submit/",
            json={
                "nonce": nonce,
                "result": result,
            },
        )

        response.raise_for_status()
        return response.json()

    def close(self) -> None:
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
