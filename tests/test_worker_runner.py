import threading
from types import SimpleNamespace

import httpx
import pytest

from worker.runner import WorkerRunner


class FakeCoordinatorClient:
    def __init__(self, lease=None):
        self.lease = lease
        self.submitted = []
        self.heartbeats = 0

    def lease_task(self):
        return self.lease

    def submit_result(self, instance_id, nonce, result):
        self.submitted.append(
            {
                "instance_id": instance_id,
                "nonce": nonce,
                "result": result,
            }
        )
        return {"status": "submitted"}

    def heartbeat(self):
        self.heartbeats += 1
        return {"status": "ok"}


class FakeExecutor:
    def __init__(self, outcome=None, error=None):
        self.outcome = outcome
        self.error = error
        self.executed = []

    def execute(self, lease):
        self.executed.append(lease)

        if self.error:
            raise self.error

        return self.outcome


@pytest.fixture
def lease():
    return {
        "instance_id": 15,
        "nonce": "test-nonce",
        "input": {
            "task_type": "math.add",
            "numbers": [10, 20],
        },
    }


@pytest.fixture
def outcome():
    return SimpleNamespace(
        instance_id=15,
        nonce="test-nonce",
        result={"result": 30},
    )


def test_runner_executes_and_submits_result(lease, outcome):
    client = FakeCoordinatorClient(lease)
    executor = FakeExecutor(outcome)

    runner = WorkerRunner(
        client=client,
        executor=executor,
        poll_interval_seconds=2,
    )

    submitted = runner.run_once()

    assert submitted is True
    assert executor.executed == [lease]
    assert client.submitted == [
        {
            "instance_id": 15,
            "nonce": "test-nonce",
            "result": {"result": 30},
        }
    ]


def test_runner_returns_false_when_no_task_is_available(outcome):
    client = FakeCoordinatorClient(lease=None)
    executor = FakeExecutor(outcome)

    runner = WorkerRunner(client, executor, 2)

    assert runner.run_once() is False
    assert executor.executed == []
    assert client.submitted == []


def test_runner_does_not_submit_when_execution_fails(lease):
    client = FakeCoordinatorClient(lease)
    executor = FakeExecutor(error=ValueError("Invalid task"))

    runner = WorkerRunner(client, executor, 2)

    assert runner.run_once() is False
    assert executor.executed == [lease]
    assert client.submitted == []


def test_runner_rejects_non_positive_poll_interval():
    client = FakeCoordinatorClient()
    executor = FakeExecutor()

    with pytest.raises(ValueError, match="Poll interval"):
        WorkerRunner(client, executor, 0)


def test_runner_retries_after_http_error():
    class FailingClient:
        def __init__(self):
            self.calls = 0

        def lease_task(self):
            self.calls += 1
            raise httpx.ConnectError(
                "Coordinator unavailable",
                request=httpx.Request(
                    "POST",
                    "http://coordinator.test/api/worker/tasks/lease/",
                ),
            )

    class StopAfterOneWait:
        def __init__(self):
            self.stopped = False

        def is_set(self):
            return self.stopped

        def wait(self, timeout):
            self.stopped = True
            return True

        def set(self):
            self.stopped = True

    client = FailingClient()
    executor = FakeExecutor()
    runner = WorkerRunner(client, executor, 0.01)
    stop_event = StopAfterOneWait()

    runner.run_forever(stop_event=stop_event)

    assert client.calls == 1
    assert executor.executed == []


def test_runner_rejects_non_positive_heartbeat_interval():
    client = FakeCoordinatorClient()
    executor = FakeExecutor()

    with pytest.raises(ValueError, match="Heartbeat interval"):
        WorkerRunner(
            client,
            executor,
            poll_interval_seconds=2,
            heartbeat_interval_seconds=0,
        )


def test_run_once_does_not_send_heartbeat(lease, outcome):
    client = FakeCoordinatorClient(lease)
    executor = FakeExecutor(outcome)

    runner = WorkerRunner(client, executor, poll_interval_seconds=2)

    runner.run_once()

    assert client.heartbeats == 0


def test_heartbeat_loop_sends_periodic_heartbeats():
    client = FakeCoordinatorClient()
    executor = FakeExecutor()
    runner = WorkerRunner(
        client,
        executor,
        poll_interval_seconds=2,
        heartbeat_interval_seconds=0.01,
    )

    stop_event = threading.Event()
    heartbeat_thread = threading.Thread(
        target=runner._heartbeat_loop,
        args=(stop_event,),
    )

    heartbeat_thread.start()
    stop_event.wait(0.055)
    stop_event.set()
    heartbeat_thread.join(timeout=1)

    assert not heartbeat_thread.is_alive()
    assert client.heartbeats >= 2


def test_heartbeat_failure_does_not_stop_heartbeat_loop():
    class FailingHeartbeatClient(FakeCoordinatorClient):
        def heartbeat(self):
            self.heartbeats += 1

            if self.heartbeats == 1:
                raise httpx.ConnectError(
                    "Coordinator unavailable",
                    request=httpx.Request(
                        "POST",
                        "http://coordinator.test/api/worker/heartbeat/",
                    ),
                )

            return {"status": "ok"}

    client = FailingHeartbeatClient()
    runner = WorkerRunner(
        client,
        FakeExecutor(),
        poll_interval_seconds=2,
        heartbeat_interval_seconds=0.01,
    )

    stop_event = threading.Event()
    heartbeat_thread = threading.Thread(
        target=runner._heartbeat_loop,
        args=(stop_event,),
    )

    heartbeat_thread.start()
    stop_event.wait(0.055)
    stop_event.set()
    heartbeat_thread.join(timeout=1)

    assert not heartbeat_thread.is_alive()
    assert client.heartbeats >= 2
