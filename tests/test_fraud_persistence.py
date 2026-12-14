import pytest
from django.core.exceptions import ValidationError
from fraud.models import WorkerRiskAssessment
from fraud.persistence import save_worker_risk_assessment
from fraud.services import (
    persist_worker_risk_assessment,
)


@pytest.fixture
def baseline():
    return {
        "risk_score": 35,
        "risk_level": "MEDIUM",
        "confidence": 0.75,
        "reasons": ["Elevated rejection rate."],
    }


@pytest.fixture
def features():
    return {
        "execution_count": 20,
        "invalid_rate": 0.2,
        "golden_accuracy": 0.9,
    }


@pytest.mark.django_db
def test_persist_baseline_assessment(tg_worker, baseline, features):
    worker, _ = tg_worker

    assessment = save_worker_risk_assessment(
        worker=worker,
        baseline=baseline,
        features=features,
        sample_size=20,
        model_version="baseline-v1",
    )

    assert assessment.worker_id == worker.pk
    assert assessment.risk_score == 35
    assert assessment.risk_level == "MEDIUM"
    assert assessment.confidence == 0.75
    assert assessment.features == features
    assert assessment.reasons == baseline["reasons"]
    assert assessment.anomaly_score is None
    assert assessment.is_anomaly is None


@pytest.mark.django_db
def test_persist_assessment_with_anomaly(
    tg_worker,
    baseline,
    features,
):
    worker, _ = tg_worker

    assessment = save_worker_risk_assessment(
        worker=worker,
        baseline=baseline,
        features=features,
        sample_size=20,
        model_version="isolation-forest-v1",
        anomaly={
            "anomaly_score": 0.42,
            "is_anomaly": True,
        },
    )

    assert assessment.anomaly_score == pytest.approx(0.42)
    assert assessment.is_anomaly is True


@pytest.mark.django_db
def test_repeated_assessments_create_history(
    tg_worker,
    baseline,
    features,
):
    worker, _ = tg_worker

    first = save_worker_risk_assessment(
        worker=worker,
        baseline=baseline,
        features=features,
        sample_size=20,
        model_version="baseline-v1",
    )

    updated_baseline = {
        **baseline,
        "risk_score": 55,
        "risk_level": "HIGH",
    }

    second = save_worker_risk_assessment(
        worker=worker,
        baseline=updated_baseline,
        features=features,
        sample_size=25,
        model_version="baseline-v2",
    )

    assert first.pk != second.pk
    assert WorkerRiskAssessment.objects.filter(worker=worker).count() == 2

    first.refresh_from_db()
    assert first.risk_score == 35
    assert second.risk_score == 55


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("risk_score", -1),
        ("risk_score", 101),
        ("risk_score", True),
        ("risk_level", "UNKNOWN"),
        ("confidence", -0.1),
        ("confidence", 1.1),
        ("confidence", float("nan")),
        ("confidence", True),
        ("reasons", "not a list"),
    ],
)
def test_invalid_baseline_is_rejected(
    tg_worker,
    baseline,
    features,
    field,
    value,
):
    worker, _ = tg_worker

    invalid_baseline = {**baseline, field: value}

    with pytest.raises(ValidationError):
        save_worker_risk_assessment(
            worker=worker,
            baseline=invalid_baseline,
            features=features,
            sample_size=20,
            model_version="baseline-v1",
        )

    assert WorkerRiskAssessment.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "anomaly",
    [
        {"anomaly_score": float("nan"), "is_anomaly": True},
        {"anomaly_score": float("inf"), "is_anomaly": True},
        {"anomaly_score": 0.5, "is_anomaly": 1},
        {"anomaly_score": True, "is_anomaly": True},
        {"is_anomaly": True},
        [],
    ],
)
def test_invalid_anomaly_is_rejected(
    tg_worker,
    baseline,
    features,
    anomaly,
):
    worker, _ = tg_worker

    with pytest.raises(ValidationError):
        save_worker_risk_assessment(
            worker=worker,
            baseline=baseline,
            features=features,
            sample_size=20,
            model_version="baseline-v1",
            anomaly=anomaly,
        )

    assert WorkerRiskAssessment.objects.count() == 0


@pytest.mark.django_db
def test_invalid_features_are_rejected(tg_worker, baseline):
    worker, _ = tg_worker

    with pytest.raises(ValidationError):
        save_worker_risk_assessment(
            worker=worker,
            baseline=baseline,
            features={"invalid": float("nan")},
            sample_size=20,
            model_version="baseline-v1",
        )

    assert WorkerRiskAssessment.objects.count() == 0


@pytest.mark.django_db
def test_invalid_sample_size_is_rejected(
    tg_worker,
    baseline,
    features,
):
    worker, _ = tg_worker

    with pytest.raises(ValidationError):
        save_worker_risk_assessment(
            worker=worker,
            baseline=baseline,
            features=features,
            sample_size=-1,
            model_version="baseline-v1",
        )

    assert WorkerRiskAssessment.objects.count() == 0


@pytest.mark.django_db
def test_empty_model_version_is_rejected(
    tg_worker,
    baseline,
    features,
):
    worker, _ = tg_worker

    with pytest.raises(ValidationError):
        save_worker_risk_assessment(
            worker=worker,
            baseline=baseline,
            features=features,
            sample_size=20,
            model_version=" ",
        )

    assert WorkerRiskAssessment.objects.count() == 0


@pytest.mark.django_db
def test_persistence_does_not_modify_worker(
    tg_worker,
    baseline,
    features,
):
    worker, _ = tg_worker

    original_status = worker.status
    original_last_seen = worker.last_seen_at

    save_worker_risk_assessment(
        worker=worker,
        baseline=baseline,
        features=features,
        sample_size=20,
        model_version="baseline-v1",
    )

    worker.refresh_from_db()

    assert worker.status == original_status
    assert worker.last_seen_at == original_last_seen


@pytest.mark.django_db
def test_persist_worker_risk_assessment_creates_baseline_history(tg_worker):
    worker, _ = tg_worker

    assessment = persist_worker_risk_assessment(worker=worker)

    assert assessment.worker_id == worker.pk
    assert assessment.model_version == "baseline-v1"
    assert assessment.risk_level == "LOW"
    assert assessment.anomaly_score is None
    assert assessment.is_anomaly is None

    assert WorkerRiskAssessment.objects.filter(worker=worker).count() == 1


@pytest.mark.django_db
def test_nonexistent_worker_is_rejected(
    tg_worker,
    baseline,
    features,
):
    worker, _ = tg_worker
    stale_worker = worker.__class__(pk=-1)

    with pytest.raises(ValidationError, match="Worker does not exist"):
        save_worker_risk_assessment(
            worker=stale_worker,
            baseline=baseline,
            features=features,
            sample_size=20,
            model_version="baseline-v1",
        )

    assert WorkerRiskAssessment.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "reasons",
    [
        ["Valid reason", 123],
        ["Valid reason", None],
        ["Valid reason", {"detail": "nested"}],
    ],
)
def test_non_string_reasons_are_rejected(
    tg_worker,
    baseline,
    features,
    reasons,
):
    worker, _ = tg_worker

    invalid_baseline = {**baseline, "reasons": reasons}

    with pytest.raises(ValidationError, match="Every baseline reason"):
        save_worker_risk_assessment(
            worker=worker,
            baseline=invalid_baseline,
            features=features,
            sample_size=20,
            model_version="baseline-v1",
        )

    assert WorkerRiskAssessment.objects.count() == 0


@pytest.mark.django_db
def test_model_version_is_trimmed(
    tg_worker,
    baseline,
    features,
):
    worker, _ = tg_worker

    assessment = save_worker_risk_assessment(
        worker=worker,
        baseline=baseline,
        features=features,
        sample_size=20,
        model_version="  baseline-v1  ",
    )

    assert assessment.model_version == "baseline-v1"


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["confidence", "anomaly_score"])
def test_oversized_numeric_values_are_rejected(
    tg_worker,
    baseline,
    features,
    field,
):
    worker, _ = tg_worker
    oversized_integer = 10**10000

    invalid_baseline = {
        **baseline,
        "confidence": oversized_integer,
    }

    anomaly = {
        "anomaly_score": oversized_integer,
        "is_anomaly": True,
    }

    with pytest.raises(ValidationError):
        save_worker_risk_assessment(
            worker=worker,
            baseline=(invalid_baseline if field == "confidence" else baseline),
            features=features,
            sample_size=20,
            model_version="baseline-v1",
            anomaly=anomaly if field == "anomaly_score" else None,
        )

    assert WorkerRiskAssessment.objects.count() == 0
