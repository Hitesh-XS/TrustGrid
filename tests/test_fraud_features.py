from datetime import timedelta

import pytest
from django.utils import timezone
from fraud.services import assess_worker_risk, extract_worker_features
from jobs.models import Job, Task
from reputation.models import ReputationEvent
from scheduler.models import TaskInstance
from validation.models import GoldenTask, GoldenTaskAssignment


@pytest.fixture
def fraud_worker(tg_worker):
    worker, _ = tg_worker
    return worker


@pytest.fixture
def fraud_job(fraud_worker):
    return Job.objects.create(
        owner=fraud_worker.owner,
        name="Fraud feature test job",
        task_count=20,
        replication_factor=1,
    )


def create_instance(
    *,
    worker,
    job,
    sequence,
    status=TaskInstance.Status.LEASED,
    result_payload=None,
    submitted_at=None,
    created_at=None,
):
    task = Task.objects.create(
        job=job,
        sequence=sequence,
        input_payload={"value": sequence},
    )

    instance = TaskInstance.objects.create(
        task=task,
        worker=worker,
        nonce_hash=f"nonce-hash-{sequence}",
        lease_expires_at=timezone.now() + timedelta(minutes=1),
        status=status,
        result_payload=result_payload,
        submitted_at=submitted_at,
    )

    if created_at is not None:
        TaskInstance.objects.filter(pk=instance.pk).update(
            created_at=created_at,
        )
        instance.refresh_from_db()

    return instance


@pytest.mark.django_db
def test_empty_worker_has_no_measurable_rates(fraud_worker):
    result = extract_worker_features(worker=fraud_worker)

    assert result["sample_size"] == 0
    assert result["features"]["invalid_rate"] is None
    assert result["features"]["lease_failure_rate"] is None
    assert result["features"]["golden_accuracy"] is None
    assert result["features"]["reputation_rejection_rate"] is None


@pytest.mark.django_db
def test_execution_and_failure_rates_are_calculated(
    fraud_worker,
    fraud_job,
):
    create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=1,
        status=TaskInstance.Status.VALID,
        result_payload={"answer": 1},
        submitted_at=timezone.now(),
    )

    create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=2,
        status=TaskInstance.Status.INVALID,
        result_payload={"answer": 2},
        submitted_at=timezone.now(),
    )

    create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=3,
        status=TaskInstance.Status.EXPIRED,
    )

    now = timezone.now()

    result = extract_worker_features(
        worker=fraud_worker,
        now=now,
    )

    features = result["features"]

    assert result["sample_size"] == 3
    assert features["execution_count"] == 3
    assert features["submitted_count"] == 2
    assert features["invalid_count"] == 1
    assert features["expired_count"] == 1
    assert features["invalid_rate"] == pytest.approx(1 / 3)
    assert features["lease_failure_rate"] == pytest.approx(1 / 3)
    assert features["submission_rate"] == pytest.approx(2 / 3)


@pytest.mark.django_db
def test_golden_accuracy_uses_reference_results(
    fraud_worker,
    fraud_job,
):
    for sequence, result_payload in (
        (1, {"answer": 42}),
        (2, {"answer": 99}),
    ):
        instance = create_instance(
            worker=fraud_worker,
            job=fraud_job,
            sequence=sequence,
            status=TaskInstance.Status.INVALID,
            result_payload=result_payload,
            submitted_at=timezone.now(),
        )

        golden_task = GoldenTask.objects.create(
            task=instance.task,
            task_type="math.add",
            reference_result={"answer": 42},
        )

        GoldenTaskAssignment.objects.create(
            golden_task=golden_task,
            worker=fraud_worker,
            task_instance=instance,
            status=GoldenTaskAssignment.Status.COMPLETED,
        )

    now = timezone.now()

    result = extract_worker_features(
        worker=fraud_worker,
        now=now,
    )

    features = result["features"]

    assert features["golden_sample_size"] == 2
    assert features["golden_correct_count"] == 1
    assert features["golden_accuracy"] == pytest.approx(0.5)


@pytest.mark.django_db
def test_reputation_outcomes_are_counted_separately(
    fraud_worker,
    fraud_job,
):
    accepted_instance = create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=1,
        status=TaskInstance.Status.VALID,
        submitted_at=timezone.now(),
        result_payload={"answer": 1},
    )

    rejected_instance = create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=2,
        status=TaskInstance.Status.INVALID,
        submitted_at=timezone.now(),
        result_payload={"answer": 2},
    )

    ReputationEvent.objects.create(
        worker=fraud_worker,
        task_instance=accepted_instance,
        outcome=ReputationEvent.Outcome.ACCEPTED,
        score_delta=1,
    )

    ReputationEvent.objects.create(
        worker=fraud_worker,
        task_instance=rejected_instance,
        outcome=ReputationEvent.Outcome.REJECTED,
        score_delta=-5,
    )

    now = timezone.now()

    result = extract_worker_features(
        worker=fraud_worker,
        now=now,
    )

    features = result["features"]

    assert features["accepted_outcomes"] == 1
    assert features["rejected_outcomes"] == 1
    assert features["reputation_rejection_rate"] == pytest.approx(0.5)


@pytest.mark.django_db
def test_old_executions_are_excluded_from_window(
    fraud_worker,
    fraud_job,
):
    now = timezone.now()

    create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=1,
        status=TaskInstance.Status.INVALID,
        created_at=now - timedelta(days=45),
    )

    create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=2,
        status=TaskInstance.Status.VALID,
        created_at=now - timedelta(days=5),
    )

    result = extract_worker_features(
        worker=fraud_worker,
        window_days=30,
        now=now,
    )

    assert result["sample_size"] == 1
    assert result["features"]["invalid_count"] == 0


@pytest.mark.django_db
@pytest.mark.parametrize("window_days", [0, -1, True, 1.5, "30"])
def test_invalid_window_is_rejected(fraud_worker, window_days):
    with pytest.raises(ValueError, match="positive integer"):
        extract_worker_features(
            worker=fraud_worker,
            window_days=window_days,
        )


@pytest.mark.django_db
def test_naive_datetime_is_rejected(fraud_worker):
    from datetime import datetime

    with pytest.raises(ValueError, match="timezone-aware"):
        extract_worker_features(
            worker=fraud_worker,
            now=datetime(2026, 1, 1),
        )


@pytest.mark.django_db
def test_assess_worker_risk_combines_features_and_scoring(fraud_worker):
    result = assess_worker_risk(worker=fraud_worker)

    assert result["worker_id"] == fraud_worker.pk
    assert result["window_days"] == 30
    assert result["sample_size"] == 0

    assert "features" in result
    assert "assessment" in result

    assert result["assessment"]["risk_score"] == 0
    assert result["assessment"]["risk_level"] == "LOW"
    assert result["assessment"]["confidence"] == 0


@pytest.mark.django_db
def test_assess_worker_risk_preserves_feature_data(
    fraud_worker,
    fraud_job,
):
    create_instance(
        worker=fraud_worker,
        job=fraud_job,
        sequence=1,
        status=TaskInstance.Status.VALID,
        result_payload={"answer": 42},
        submitted_at=timezone.now(),
    )

    result = assess_worker_risk(worker=fraud_worker)

    assert result["features"]["execution_count"] == 1
    assert result["assessment"]["sample_size"] == 1
    assert isinstance(result["assessment"]["reasons"], list)


@pytest.mark.django_db
def test_assess_worker_risk_does_not_modify_worker(fraud_worker):
    original_status = fraud_worker.status
    original_last_seen = fraud_worker.last_seen_at

    assess_worker_risk(worker=fraud_worker)

    fraud_worker.refresh_from_db()

    assert fraud_worker.status == original_status
    assert fraud_worker.last_seen_at == original_last_seen
    assert not hasattr(fraud_worker, "_fraud_assessment_written")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "status",
    ["offline", "suspended", "revoked"],
)
def test_historical_features_support_inactive_workers(
    fraud_worker,
    status,
):
    fraud_worker.status = status
    fraud_worker.save(update_fields=["status"])

    result = extract_worker_features(worker=fraud_worker)

    assert result["worker_id"] == fraud_worker.pk
    assert result["sample_size"] == 0


@pytest.mark.django_db
def test_feature_extraction_rejects_deleted_worker(fraud_worker):
    worker_id = fraud_worker.pk
    type(fraud_worker).objects.filter(pk=worker_id).delete()

    with pytest.raises(ValueError, match="Worker does not exist"):
        extract_worker_features(worker=fraud_worker)


@pytest.mark.django_db
def test_feature_extraction_rejects_unsaved_worker(fraud_worker):
    fraud_worker.pk = None

    with pytest.raises(ValueError, match="saved"):
        extract_worker_features(worker=fraud_worker)
