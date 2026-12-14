"""Run a real, local TrustGrid end-to-end demonstration."""

import json
from uuid import uuid4

import httpx
from accounts.models import Owner
from accounts.services import create_worker
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application
from fraud.services import persist_worker_risk_assessment
from ledger.services import get_worker_credit_balance
from reputation.models import WorkerReputation
from scheduler.models import TaskInstance
from validation.models import TaskValidation

from jobs.models import Job, Task
from jobs.services import create_job
from worker.client import CoordinatorClient
from worker.config import WorkerConfig
from worker.executor import TaskExecutor
from worker.runner import WorkerRunner


class Command(BaseCommand):
    help = "Run an isolated TrustGrid end-to-end demonstration."

    def handle(self, *args, **options):
        demo_id = uuid4().hex[:12]

        self.stdout.write("Creating isolated TrustGrid demo resources...")

        owner = Owner.objects.create(
            name=f"TrustGrid Demo Owner {demo_id}",
            slug=f"trustgrid-demo-{demo_id}",
        )

        workers = []
        api_keys = []

        for index in range(2):
            worker, api_key = create_worker(
                owner=owner,
                name=f"TrustGrid Demo Worker {index + 1} {demo_id}",
            )
            workers.append(worker)
            api_keys.append(api_key)

        # Both workers must share a platform class for validation quorum.
        for worker in workers:
            worker.platform_class = "cpu"
            worker.save(update_fields=["platform_class"])

        job = create_job(
            owner=owner,
            name=f"TrustGrid End-to-End Demo {demo_id}",
            metadata={
                "source": "run_trustgrid_demo",
                "demo_id": demo_id,
            },
            task_payloads=[
                {
                    "task_type": "math.add",
                    "numbers": [10, 20, 30, 40],
                }
            ],
            replication_factor=2,
        )

        task = Task.objects.get(job=job, sequence=0)

        self.stdout.write("Executing the task through the worker HTTP API...")

        application = get_wsgi_application()
        executor = TaskExecutor()

        for worker, api_key in zip(workers, api_keys, strict=True):
            config = WorkerConfig(
                coordinator_url="http://localhost",
                api_key=api_key,
                poll_interval_seconds=0.01,
                request_timeout_seconds=5,
            )

            try:
                with CoordinatorClient(
                    config,
                    transport=httpx.WSGITransport(app=application),
                ) as client:
                    runner = WorkerRunner(
                        client=client,
                        executor=executor,
                        poll_interval_seconds=config.poll_interval_seconds,
                    )
                    submitted = runner.run_once()

            except Exception as exc:
                raise CommandError(
                    f"Worker {worker.name!r} failed during execution: {exc}"
                ) from exc

            if not submitted:
                raise CommandError(f"Worker {worker.name!r} did not submit a task result.")

        task.refresh_from_db()
        job.refresh_from_db()

        validation = TaskValidation.objects.filter(task=task).first()

        if (
            task.status != Task.Status.COMPLETE
            or job.status != Job.Status.COMPLETE
            or validation is None
            or validation.status != TaskValidation.Status.ACCEPTED
        ):
            raise CommandError(
                "The demo task did not reach an accepted, completed state. "
                f"Task={task.status}, Job={job.status}, "
                f"Validation={validation.status if validation else 'missing'}."
            )

        instances = list(
            TaskInstance.objects.filter(task=task).select_related("worker").order_by("worker_id")
        )

        if len(instances) != 2 or any(
            instance.status != TaskInstance.Status.VALID for instance in instances
        ):
            raise CommandError("Expected two valid worker executions.")

        self.stdout.write("Persisting worker risk assessments...")

        worker_reports = []

        for worker in workers:
            assessment = persist_worker_risk_assessment(worker=worker)

            reputation, _ = WorkerReputation.objects.get_or_create(
                worker=worker,
            )

            worker_reports.append(
                {
                    "worker_id": worker.pk,
                    "worker_name": worker.name,
                    "platform_class": worker.platform_class,
                    "execution_status": TaskInstance.objects.get(
                        task=task,
                        worker=worker,
                    ).status,
                    "reputation_score": reputation.score,
                    "accepted_tasks": reputation.accepted_tasks,
                    "rejected_tasks": reputation.rejected_tasks,
                    "credit_balance": get_worker_credit_balance(worker),
                    "fraud_assessment": {
                        "id": assessment.pk,
                        "risk_score": assessment.risk_score,
                        "risk_level": assessment.risk_level,
                        "confidence": assessment.confidence,
                        "sample_size": assessment.sample_size,
                        "model_version": assessment.model_version,
                        "reasons": assessment.reasons,
                    },
                }
            )

        report = {
            "demo_id": demo_id,
            "owner_id": owner.pk,
            "job": {
                "id": job.pk,
                "name": job.name,
                "status": job.status,
                "task_count": job.task_count,
                "replication_factor": job.replication_factor,
            },
            "task": {
                "id": task.pk,
                "status": task.status,
                "input": task.input_payload,
                "accepted_result": validation.accepted_result,
            },
            "validation": {
                "status": validation.status,
                "platform_class": validation.platform_class,
                "agreeing_worker_ids": validation.agreeing_worker_ids,
                "dissenting_worker_ids": validation.dissenting_worker_ids,
            },
            "workers": worker_reports,
        }

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("TrustGrid demo completed successfully."))
        self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
