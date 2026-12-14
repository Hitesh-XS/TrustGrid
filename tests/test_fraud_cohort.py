from datetime import timedelta

import pytest
from accounts.services import create_worker
from django.utils import timezone
from fraud.models import WorkerRiskAssessment
from fraud.policies import IsolationForestPolicy
from fraud.services import assess_worker_cohort_anomalies, persist_worker_cohort_assessments
from jobs.models import Job, Task
from ledger.models import CreditTransaction
from reputation.models import ReputationEvent
from scheduler.models import TaskInstance


@pytest.fixture
def fraud_workers(tg_owner):
    return [create_worker(tg_owner, f"Fraud Cohort Worker {index}")[0] for index in range(10)]


@pytest.fixture
def fraud_cohort_job(tg_owner):
    return Job.objects.create(
        owner=tg_owner,
        name="Fraud cohort integration job",
        task_count=100,
        replication_factor=1,
    )


def create_worker_history(*, workers, job):
    now = timezone.now()
    sequence = 0

    for worker in workers:
        for _ in range(10):
            sequence += 1

            task = Task.objects.create(
                job=job,
                sequence=sequence,
                input_payload={"value": sequence},
            )

            TaskInstance.objects.create(
                task=task,
                worker=worker,
                nonce_hash=f"cohort-nonce-{sequence}",
                lease_expires_at=now + timedelta(minutes=1),
                status=TaskInstance.Status.VALID,
                result_payload={"answer": sequence},
                submitted_at=now,
            )


@pytest.mark.django_db
def test_empty_cohort_returns_insufficient_data():
    result = assess_worker_cohort_anomalies(workers=[])

    assert result["window_days"] == 30
    assert result["detection"]["status"] == "insufficient_data"
    assert result["detection"]["cohort_size"] == 0
    assert result["detection"]["assessments"] == []


@pytest.mark.django_db
def test_small_cohort_returns_insufficient_data(tg_worker):
    worker, _ = tg_worker

    result = assess_worker_cohort_anomalies(
        workers=[worker],
        policy=IsolationForestPolicy(min_cohort_size=3),
    )

    assert result["detection"]["status"] == "insufficient_data"
    assert result["detection"]["cohort_size"] == 0
    assert result["detection"]["assessments"] == []


@pytest.mark.django_db
def test_cohort_service_assesses_multiple_workers(
    fraud_workers,
    fraud_cohort_job,
):
    create_worker_history(
        workers=fraud_workers,
        job=fraud_cohort_job,
    )

    result = assess_worker_cohort_anomalies(
        workers=fraud_workers,
    )

    detection = result["detection"]

    assert result["window_days"] == 30
    assert detection["status"] == "completed"
    assert detection["cohort_size"] == 10
    assert len(detection["assessments"]) == 10

    assessed_ids = {item["worker_id"] for item in detection["assessments"]}

    assert assessed_ids == {worker.pk for worker in fraud_workers}


@pytest.mark.django_db
def test_cohort_service_excludes_workers_with_insufficient_history(
    fraud_workers,
    fraud_cohort_job,
):
    create_worker_history(
        workers=fraud_workers[:9],
        job=fraud_cohort_job,
    )

    result = assess_worker_cohort_anomalies(
        workers=fraud_workers,
    )

    detection = result["detection"]

    assert detection["status"] == "insufficient_data"
    assert detection["cohort_size"] == 9
    assert fraud_workers[-1].pk in detection["excluded"]


@pytest.mark.django_db
def test_cohort_service_preserves_worker_and_accounting_data(
    fraud_workers,
    fraud_cohort_job,
):
    create_worker_history(
        workers=fraud_workers,
        job=fraud_cohort_job,
    )

    original_statuses = {worker.pk: worker.status for worker in fraud_workers}

    original_last_seen = {worker.pk: worker.last_seen_at for worker in fraud_workers}

    original_reputation_events = ReputationEvent.objects.count()
    original_credit_transactions = CreditTransaction.objects.count()

    assess_worker_cohort_anomalies(workers=fraud_workers)

    for worker in fraud_workers:
        worker.refresh_from_db()

        assert worker.status == original_statuses[worker.pk]
        assert worker.last_seen_at == original_last_seen[worker.pk]

    assert ReputationEvent.objects.count() == original_reputation_events
    assert CreditTransaction.objects.count() == original_credit_transactions


@pytest.mark.django_db
@pytest.mark.parametrize("window_days", [0, -1, True, 1.5, "30"])
def test_cohort_service_rejects_invalid_window(
    tg_worker,
    window_days,
):
    worker, _ = tg_worker

    with pytest.raises(ValueError, match="positive integer"):
        assess_worker_cohort_anomalies(
            workers=[worker],
            window_days=window_days,
        )


@pytest.mark.django_db
def test_cohort_service_uses_requested_window(
    fraud_workers,
    fraud_cohort_job,
):
    create_worker_history(
        workers=fraud_workers,
        job=fraud_cohort_job,
    )

    result = assess_worker_cohort_anomalies(
        workers=fraud_workers,
        window_days=7,
    )

    assert result["window_days"] == 7
    assert result["detection"]["status"] == "completed"


@pytest.mark.django_db
def test_persist_cohort_assessments_with_completed_anomaly_detection(
    fraud_workers,
    fraud_cohort_job,
):
    create_worker_history(
        workers=fraud_workers,
        job=fraud_cohort_job,
    )

    result = persist_worker_cohort_assessments(
        workers=fraud_workers,
    )

    detection = result["detection"]
    assessments = result["assessments"]

    assert detection["status"] == "completed"
    assert len(assessments) == 10

    assert WorkerRiskAssessment.objects.count() == 10

    for assessment in assessments:
        assert assessment.anomaly_score is not None
        assert isinstance(assessment.is_anomaly, bool)
        assert assessment.model_version == ("baseline-v1+isolation-forest-v1")


@pytest.mark.django_db
def test_persist_cohort_assessments_when_ml_data_is_insufficient(
    fraud_workers,
    fraud_cohort_job,
):
    create_worker_history(
        workers=fraud_workers[:9],
        job=fraud_cohort_job,
    )

    result = persist_worker_cohort_assessments(
        workers=fraud_workers,
    )

    assert result["detection"]["status"] == "insufficient_data"
    assert len(result["assessments"]) == 10
    assert WorkerRiskAssessment.objects.count() == 10

    for assessment in result["assessments"]:
        assert assessment.anomaly_score is None
        assert assessment.is_anomaly is None
        assert assessment.model_version == ("baseline-v1+isolation-forest-v1")


@pytest.mark.django_db
def test_persist_cohort_assessments_includes_ml_excluded_workers(
    fraud_workers,
    fraud_cohort_job,
    tg_owner,
):
    create_worker_history(
        workers=fraud_workers,
        job=fraud_cohort_job,
    )

    excluded_worker, _ = create_worker(
        tg_owner,
        "Worker excluded from ML cohort",
    )

    workers = [*fraud_workers, excluded_worker]

    result = persist_worker_cohort_assessments(workers=workers)

    assert result["detection"]["status"] == "completed"
    assert result["detection"]["cohort_size"] == 10
    assert excluded_worker.pk in result["detection"]["excluded"]

    assert WorkerRiskAssessment.objects.count() == 11

    excluded_assessment = WorkerRiskAssessment.objects.get(
        worker=excluded_worker,
    )

    assert excluded_assessment.risk_level == "LOW"
    assert excluded_assessment.anomaly_score is None
    assert excluded_assessment.is_anomaly is None


@pytest.mark.django_db
def test_cohort_rejects_duplicate_workers(tg_worker):
    worker, _ = tg_worker

    with pytest.raises(ValueError, match="duplicate workers"):
        assess_worker_cohort_anomalies(
            workers=[worker, worker],
        )


@pytest.mark.django_db
def test_cohort_rejects_deleted_worker(tg_worker):
    worker, _ = tg_worker

    worker_id = worker.pk
    type(worker).objects.filter(pk=worker_id).delete()

    with pytest.raises(ValueError, match="Worker does not exist"):
        assess_worker_cohort_anomalies(
            workers=[worker],
        )


@pytest.mark.django_db
def test_empty_cohort_still_validates_window():
    with pytest.raises(ValueError, match="positive integer"):
        assess_worker_cohort_anomalies(
            workers=[],
            window_days=0,
        )


@pytest.mark.django_db
def test_empty_cohort_rejects_invalid_policy():
    with pytest.raises(ValueError, match="IsolationForestPolicy"):
        assess_worker_cohort_anomalies(
            workers=[],
            policy={},
        )


@pytest.mark.django_db
def test_persist_empty_cohort_validates_baseline_model_version():
    with pytest.raises(ValueError, match="non-empty string"):
        persist_worker_cohort_assessments(
            workers=[],
            baseline_model_version=" ",
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "baseline_model_version",
    [None, "", "   ", 123, {}, []],
)
def test_persist_cohort_rejects_invalid_model_version(
    fraud_workers,
    baseline_model_version,
):
    with pytest.raises(ValueError, match="non-empty string"):
        persist_worker_cohort_assessments(
            workers=fraud_workers,
            baseline_model_version=baseline_model_version,
        )


@pytest.mark.django_db
def test_persist_cohort_rejects_duplicate_workers(tg_worker):
    worker, _ = tg_worker

    with pytest.raises(ValueError, match="duplicate workers"):
        persist_worker_cohort_assessments(
            workers=[worker, worker],
        )
