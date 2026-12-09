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

    transport = httpx.MockTransport(handler)

    with CoordinatorClient(config, transport=transport) as client:
        result = client.lease_task()

    assert result["instance_id"] == 10
    assert result["task"]["id"] == 5


def test_lease_task_returns_none_when_no_tasks(config):
    transport = httpx.MockTransport(lambda request: httpx.Response(204))

    with CoordinatorClient(config, transport=transport) as client:
        assert client.lease_task() is None


def test_submit_result_sends_correct_payload(config):
    def handler(request):
        assert request.url.path == "/api/worker/tasks/10/submit/"
        assert request.headers["Authorization"] == "Bearer test-worker-key"

        assert request.read() == (b'{"nonce":"test-nonce","result":{"output":42}}')

        return httpx.Response(
            200,
            json={"status": "submitted"},
        )

    transport = httpx.MockTransport(handler)

    with CoordinatorClient(config, transport=transport) as client:
        result = client.submit_result(
            instance_id=10,
            nonce="test-nonce",
            result={"output": 42},
        )

    assert result["status"] == "submitted"


def test_http_error_is_propagated(config):
    transport = httpx.MockTransport(lambda request: httpx.Response(403))

    with CoordinatorClient(config, transport=transport) as client:
        with pytest.raises(httpx.HTTPStatusError):
            client.lease_task()



def test_heartbeat_sends_authenticated_request(config):
    def handler(request):
        assert request.url.path == "/api/worker/heartbeat/"
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer test-worker-key"

        return httpx.Response(
            200,
            json={
                "status": "ok",
                "last_seen_at": "2026-12-09T12:00:00+00:00",
            },
        )

    transport = httpx.MockTransport(handler)

    with CoordinatorClient(config, transport=transport) as client:
        result = client.heartbeat()

    assert result["status"] == "ok"
    assert result["last_seen_at"] is not None
