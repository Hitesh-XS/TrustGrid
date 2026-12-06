
import httpx
import pytest

from worker.client import CoordinatorClient
from worker.config import WorkerConfig


@pytest.fixture
def config():
    return WorkerConfig(
        coordinator_url="http://coordinator.test",
        api_key="test-worker-key",
    )


def test_lease_task_returns_task(config):
    def handler(request):
        assert request.url.path == "/api/worker/tasks/lease/"
        assert request.headers["Authorization"] == "Bearer test-worker-key"

        return httpx.Response(
            200,
            json={
                "instance_id": 10,
                "nonce": "test-nonce",
                "task": {"id": 5},
            },
        )

    client = CoordinatorClient(config)
    client._client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url=config.coordinator_url,
    )

    try:
        result = client.lease_task()
        assert result["instance_id"] == 10
        assert result["task"]["id"] == 5
    finally:
        client.close()


def test_lease_task_returns_none_when_no_tasks(config):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(204)
    )

    client = CoordinatorClient(config)
    client._client = httpx.Client(
        transport=transport,
        base_url=config.coordinator_url,
    )

    try:
        assert client.lease_task() is None
    finally:
        client.close()


def test_submit_result_sends_correct_payload(config):
    def handler(request):
        assert request.url.path == "/api/worker/tasks/10/submit/"
        assert request.headers["Authorization"] == "Bearer test-worker-key"

        assert request.read() == (
            b'{"nonce":"test-nonce","result":{"output":42}}'
        )

        return httpx.Response(
            200,
            json={"status": "submitted"},
        )

    client = CoordinatorClient(config)
    client._client = httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url=config.coordinator_url,
    )

    try:
        result = client.submit_result(
            instance_id=10,
            nonce="test-nonce",
            result={"output": 42},
        )

        assert result["status"] == "submitted"
    finally:
        client.close()


def test_http_error_is_propagated(config):
    transport = httpx.MockTransport(
        lambda request: httpx.Response(403)
    )

    client = CoordinatorClient(config)
    client._client = httpx.Client(
        transport=transport,
        base_url=config.coordinator_url,
    )

    try:
        with pytest.raises(httpx.HTTPStatusError):
            client.lease_task()
    finally:
        client.close()
