import logging
import os
import signal
import threading

from worker.client import CoordinatorClient
from worker.config import WorkerConfig
from worker.executor import TaskExecutor
from worker.runner import WorkerRunner

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("TRUSTGRID_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    config = WorkerConfig.from_env()
    stop_event = threading.Event()

    def request_shutdown(signum, frame) -> None:
        logger.info("Received shutdown signal %s.", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)

    logger.info("Starting TrustGrid worker for %s.", config.coordinator_url)

    with CoordinatorClient(config) as client:
        runner = WorkerRunner(
            client=client,
            executor=TaskExecutor(),
            poll_interval_seconds=config.poll_interval_seconds,
        )
        runner.run_forever(stop_event=stop_event)


if __name__ == "__main__":
    main()
