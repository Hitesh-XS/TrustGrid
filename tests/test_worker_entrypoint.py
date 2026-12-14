from worker.config import WorkerConfig


def test_main_starts_runner_and_closes_client(monkeypatch):
    from worker import __main__ as entrypoint

    config = WorkerConfig(
        coordinator_url="https://coordinator.example.com",
        api_key="test-worker-key",
        poll_interval_seconds=3,
    )
    captured = {}

    class FakeClient:
        def __init__(self, received_config):
            captured["config"] = received_config

        def __enter__(self):
            captured["entered"] = True
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            captured["closed"] = True

    class FakeRunner:
        def __init__(self, client, executor, poll_interval_seconds):
            captured["client"] = client
            captured["executor"] = executor
            captured["poll_interval"] = poll_interval_seconds

        def run_forever(self, stop_event):
            captured["stop_event"] = stop_event
            stop_event.set()

    monkeypatch.setattr(entrypoint.WorkerConfig, "from_env", lambda: config)
    monkeypatch.setattr(entrypoint, "CoordinatorClient", FakeClient)
    monkeypatch.setattr(entrypoint, "WorkerRunner", FakeRunner)
    monkeypatch.setattr(entrypoint.signal, "signal", lambda *args: None)

    entrypoint.main()

    assert captured["config"] is config
    assert captured["entered"] is True
    assert captured["closed"] is True
    assert captured["poll_interval"] == 3
    assert isinstance(captured["executor"], entrypoint.TaskExecutor)
    assert captured["stop_event"].is_set()


def test_main_requires_worker_api_key(monkeypatch):
    from worker import __main__ as entrypoint

    monkeypatch.setattr(
        entrypoint.WorkerConfig,
        "from_env",
        lambda: (_ for _ in ()).throw(
            ValueError("TRUSTGRID_WORKER_API_KEY environment variable is required.")
        ),
    )

    import pytest

    with pytest.raises(ValueError, match="API_KEY"):
        entrypoint.main()
