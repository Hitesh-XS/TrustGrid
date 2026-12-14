import json
from io import StringIO

import pytest
from accounts.models import Owner, Worker
from django.core.management import call_command
from fraud.models import WorkerRiskAssessment
from jobs.models import Job, Task
from ledger.models import CreditTransaction
from reputation.models import ReputationEvent, WorkerReputation
from scheduler.models import TaskInstance
from validation.models import TaskValidation


@pytest.mark.django_db(transaction=True)
def test_trustgrid_demo_runs_real_replicated_workflow():
    output = StringIO()

    call_command(
        "run_trustgrid_demo",
        stdout=output,
    )

    text = output.getvalue()
    assert "TrustGrid demo completed successfully." in text

    report_start = text.index("{")
    report = json.loads(text[report_start:])

    owner = Owner.objects.get(pk=report["owner_id"])
    job = Job.objects.get(pk=report["job"]["id"])
    task = Task.objects.get(pk=report["task"]["id"])
    validation = TaskValidation.objects.get(task=task)

    workers = list(Worker.objects.filter(owner=owner))
    instances = list(TaskInstance.objects.filter(task=task))

    assert len(workers) == 2
    assert len(instances) == 2

    assert job.status == Job.Status.COMPLETE
    assert task.status == Task.Status.COMPLETE

    assert validation.status == TaskValidation.Status.ACCEPTED
    assert validation.accepted_result == {"result": 100}
    assert len(validation.agreeing_worker_ids) == 2
    assert validation.dissenting_worker_ids == []

    assert all(instance.status == TaskInstance.Status.VALID for instance in instances)

    assert CreditTransaction.objects.filter(task=task).count() == 2
    assert (
        ReputationEvent.objects.filter(
            task_instance__task=task,
            outcome=ReputationEvent.Outcome.ACCEPTED,
        ).count()
        == 2
    )

    assert (
        WorkerReputation.objects.filter(
            worker__owner=owner,
            accepted_tasks=1,
            rejected_tasks=0,
        ).count()
        == 2
    )

    assert (
        WorkerRiskAssessment.objects.filter(
            worker__owner=owner,
        ).count()
        == 2
    )

    assert len(report["workers"]) == 2

    for worker_report in report["workers"]:
        assert worker_report["execution_status"] == TaskInstance.Status.VALID
        assert worker_report["accepted_tasks"] == 1
        assert worker_report["rejected_tasks"] == 0
        assert worker_report["credit_balance"] > 0
        assert worker_report["fraud_assessment"]["id"] is not None
