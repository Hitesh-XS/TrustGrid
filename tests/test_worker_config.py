import pytest

from worker.config import WorkerConfig


def test_loads_configuration_from_environment():
    config = WorkerConfig.from_env(
        {
            "TRUSTGRID_COORDINATOR_URL": "http://localhost:8000/",
            "TRUSTGRID_WORKER_API_KEY": "tg_live_test.secret",
            "TRUSTGRID_POLL_INTERVAL_SECONDS": "3",
            "TRUSTGRID_REQUEST_TIMEOUT_SECONDS": "15",
        }
    )

    assert config.coordinator_url == "http://localhost:8000"
    assert config.api_key == "tg_live_test.secret"
    assert config.poll_interval_seconds == 3.0
    assert config.request_timeout_seconds == 15.0


def test_uses_default_timing_configuration():
    config = WorkerConfig.from_env({"TRUSTGRID_WORKER_API_KEY": "test-key"})

    assert config.poll_interval_seconds == 2.0
    assert config.request_timeout_seconds == 10.0


def test_requires_worker_api_key():
    with pytest.raises(ValueError, match="API_KEY"):
        WorkerConfig.from_env({})


def test_rejects_invalid_coordinator_url():
    with pytest.raises(ValueError, match="HTTP or HTTPS"):
        WorkerConfig(
            coordinator_url="ftp://localhost",
            api_key="test-key",
        )


def test_rejects_empty_api_key():
    with pytest.raises(ValueError, match="API key"):
        WorkerConfig(
            coordinator_url="http://localhost:8000",
            api_key=" ",
        )


def test_rejects_zero_poll_interval():
    with pytest.raises(ValueError, match="Poll interval"):
        WorkerConfig(
            coordinator_url="http://localhost:8000",
            api_key="test-key",
            poll_interval_seconds=0,
        )


def test_rejects_negative_request_timeout():
    with pytest.raises(ValueError, match="Request timeout"):
        WorkerConfig(
            coordinator_url="http://localhost:8000",
            api_key="test-key",
            request_timeout_seconds=-1,
        )


def test_rejects_non_numeric_timing_configuration():
    with pytest.raises(ValueError, match="valid numbers"):
        WorkerConfig.from_env(
            {
                "TRUSTGRID_WORKER_API_KEY": "test-key",
                "TRUSTGRID_POLL_INTERVAL_SECONDS": "fast",
            }
        )
