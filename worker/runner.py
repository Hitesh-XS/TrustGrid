
import logging
import threading

import httpx

from worker.client import CoordinatorClient
from worker.executor import TaskExecutor

logger = logging.getLogger(__name__)


class WorkerRunner:
    def __init__(
        self,
        client: CoordinatorClient,
        executor: TaskExecutor,
        poll_interval_seconds: float,
        heartbeat_interval_seconds: float = 15.0,
    ) -> None:
        if poll_interval_seconds <= 0:
            raise ValueError("Poll interval must be greater than zero.")

        if heartbeat_interval_seconds <= 0:
            raise ValueError("Heartbeat interval must be greater than zero.")

        self.client = client
        self.executor = executor
        self.poll_interval_seconds = poll_interval_seconds
        self.heartbeat_interval_seconds = heartbeat_interval_seconds

    def run_once(self) -> bool:
        """
        Process one available task.

        Returns True if a result was successfully submitted.
        Returns False if no task was available or execution failed.
        """
        lease = self.client.lease_task()

        if lease is None:
            logger.debug("No task available.")
            return False

        try:
            outcome = self.executor.execute(lease)
        except Exception:
            instance_id = lease.get("instance_id") if isinstance(lease, dict) else None

            logger.exception(
                "Task execution failed for lease %s.",
                instance_id,
            )
            return False

        self.client.submit_result(
            instance_id=outcome.instance_id,
            nonce=outcome.nonce,
            result=outcome.result,
        )

        logger.info(
            "Successfully submitted result for task instance %s.",
            outcome.instance_id,
        )
        return True

    def _heartbeat_loop(self, stop_event: threading.Event) -> None:
        """Send periodic heartbeats independently of task execution."""
        while not stop_event.wait(self.heartbeat_interval_seconds):
            try:
                self.client.heartbeat()
                logger.debug("Worker heartbeat sent.")
            except httpx.HTTPError:
                logger.exception("Worker heartbeat failed. Will retry.")
            except Exception:
                logger.exception("Unexpected error while sending worker heartbeat.")

    def run_forever(
        self,
        stop_event: threading.Event | None = None,
    ) -> None:
        """
        Continuously poll the coordinator until stop_event is set.

        A separate thread sends heartbeats while tasks are being processed.
        """
        if stop_event is None:
            stop_event = threading.Event()

        heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            args=(stop_event,),
            name="trustgrid-heartbeat",
            daemon=True,
        )

        logger.info("TrustGrid worker started.")
        heartbeat_thread.start()

        try:
            while not stop_event.is_set():
                try:
                    self.run_once()
                except httpx.HTTPError:
                    logger.exception("Coordinator request failed. Will retry.")

                stop_event.wait(self.poll_interval_seconds)
        finally:
            stop_event.set()
            heartbeat_thread.join()
            logger.info("TrustGrid worker stopped.")
