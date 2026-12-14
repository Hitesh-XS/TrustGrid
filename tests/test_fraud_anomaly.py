import pytest
from fraud.anomaly import detect_cohort_anomalies
from fraud.policies import IsolationForestPolicy


def make_report(
    worker_id,
    *,
    golden_accuracy=0.95,
    rejection_rate=0.05,
    invalid_rate=0.05,
    submission_rate=0.95,
    execution_count=30,
):
    return {
        "worker_id": worker_id,
        "sample_size": execution_count,
        "features": {
            "execution_count": execution_count,
            "golden_sample_size": 10,
            "golden_accuracy": golden_accuracy,
            "accepted_outcomes": 19,
            "rejected_outcomes": 1,
            "reputation_rejection_rate": rejection_rate,
            "invalid_rate": invalid_rate,
            "submission_rate": submission_rate,
        },
    }


def test_small_cohort_returns_insufficient_data():
    reports = [make_report(1), make_report(2)]

    result = detect_cohort_anomalies(
        reports,
        IsolationForestPolicy(min_cohort_size=3),
    )

    assert result["status"] == "insufficient_data"
    assert result["cohort_size"] == 2
    assert result["assessments"] == []


def test_detects_anomalous_worker_in_synthetic_cohort():
    reports = [
        make_report(
            worker_id,
            golden_accuracy=0.93 + (worker_id % 5) * 0.01,
            rejection_rate=0.04 + (worker_id % 4) * 0.01,
            invalid_rate=0.03 + (worker_id % 3) * 0.01,
            submission_rate=0.94 + (worker_id % 4) * 0.01,
        )
        for worker_id in range(1, 21)
    ]

    reports.append(
        make_report(
            21,
            golden_accuracy=0.05,
            rejection_rate=0.95,
            invalid_rate=0.95,
            submission_rate=0.05,
        )
    )

    result = detect_cohort_anomalies(
        reports,
        IsolationForestPolicy(
            contamination=0.05,
            random_state=42,
        ),
    )

    assert result["status"] == "completed"
    assert result["cohort_size"] == 21

    assessments = {item["worker_id"]: item for item in result["assessments"]}

    assert assessments[21]["is_anomaly"] is True
    assert assessments[21]["anomaly_score"] > 0


def test_detection_is_deterministic():
    reports = [
        make_report(
            worker_id,
            golden_accuracy=0.93 + (worker_id % 5) * 0.01,
            rejection_rate=0.04 + (worker_id % 4) * 0.01,
            invalid_rate=0.03 + (worker_id % 3) * 0.01,
            submission_rate=0.94 + (worker_id % 4) * 0.01,
        )
        for worker_id in range(1, 21)
    ]

    policy = IsolationForestPolicy(
        contamination=0.05,
        random_state=42,
    )

    first = detect_cohort_anomalies(reports, policy)
    second = detect_cohort_anomalies(reports, policy)

    assert first["assessments"] == second["assessments"]


def test_workers_with_insufficient_history_are_excluded():
    reports = [make_report(worker_id) for worker_id in range(1, 11)]

    reports.append(make_report(11, execution_count=5))

    result = detect_cohort_anomalies(
        reports,
        IsolationForestPolicy(min_cohort_size=10),
    )

    assert result["status"] == "completed"
    assert result["cohort_size"] == 10
    assert 11 in result["excluded"]


def test_missing_evidence_does_not_crash_detector():
    reports = [make_report(worker_id) for worker_id in range(1, 11)]

    reports[0]["features"]["golden_sample_size"] = 0
    reports[0]["features"]["golden_accuracy"] = None
    reports[0]["features"]["accepted_outcomes"] = 0
    reports[0]["features"]["rejected_outcomes"] = 0
    reports[0]["features"]["reputation_rejection_rate"] = None

    result = detect_cohort_anomalies(reports)

    assert result["status"] == "completed"
    assert len(result["assessments"]) == 10


@pytest.mark.parametrize(
    "options",
    [
        {"n_estimators": 0},
        {"n_estimators": True},
        {"min_cohort_size": 1},
        {"min_cohort_size": True},
        {"random_state": True},
        {"contamination": 0},
        {"contamination": 0.9},
        {"contamination": True},
        {"contamination": float("nan")},
        {"model_version": ""},
        {"min_execution_samples": 0},
    ],
)
def test_invalid_policy_is_rejected(options):
    policy = IsolationForestPolicy(**options)

    with pytest.raises(ValueError):
        detect_cohort_anomalies([], policy)


def test_anomaly_detection_does_not_modify_input_reports():
    reports = [make_report(worker_id) for worker_id in range(1, 11)]
    original = repr(reports)

    detect_cohort_anomalies(reports)

    assert repr(reports) == original


@pytest.mark.parametrize(
    "policy",
    [{}, [], "", False, 0],
)
def test_falsey_invalid_policy_is_rejected(policy):
    with pytest.raises(ValueError, match="IsolationForestPolicy"):
        detect_cohort_anomalies([], policy)


def test_extremely_large_contamination_is_rejected():
    policy = IsolationForestPolicy(
        contamination=10**10000,
    )

    with pytest.raises(ValueError, match="contamination"):
        detect_cohort_anomalies([], policy)
