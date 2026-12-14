import numpy as np
import pytest
from fraud.ml_features import FEATURE_NAMES, prepare_cohort_features


def make_report(
    worker_id,
    *,
    execution_count=20,
    golden_sample_size=10,
    golden_accuracy=0.9,
    accepted_outcomes=15,
    rejected_outcomes=5,
    invalid_rate=0.1,
    submission_rate=0.9,
    reputation_rejection_rate=0.25,
):
    return {
        "worker_id": worker_id,
        "sample_size": execution_count,
        "features": {
            "execution_count": execution_count,
            "golden_sample_size": golden_sample_size,
            "golden_accuracy": golden_accuracy,
            "accepted_outcomes": accepted_outcomes,
            "rejected_outcomes": rejected_outcomes,
            "reputation_rejection_rate": reputation_rejection_rate,
            "invalid_rate": invalid_rate,
            "submission_rate": submission_rate,
        },
    }


def test_prepares_cohort_matrix_and_preserves_worker_ids():
    reports = [
        make_report(1),
        make_report(2, golden_accuracy=0.7),
        make_report(3, invalid_rate=0.4),
    ]

    result = prepare_cohort_features(reports)

    assert result["worker_ids"] == (1, 2, 3)
    assert result["feature_names"] == FEATURE_NAMES
    assert result["matrix"].shape == (3, len(FEATURE_NAMES))
    assert result["matrix"].dtype == np.float64
    assert result["excluded"] == {}


def test_excludes_workers_with_insufficient_execution_samples():
    reports = [
        make_report(1, execution_count=20),
        make_report(2, execution_count=9),
        make_report(3, execution_count=0),
    ]

    result = prepare_cohort_features(
        reports,
        min_execution_samples=10,
    )

    assert result["worker_ids"] == (1,)
    assert result["matrix"].shape == (1, len(FEATURE_NAMES))
    assert set(result["excluded"]) == {2, 3}


def test_missing_golden_evidence_is_median_imputed_and_flagged():
    reports = [
        make_report(1, golden_accuracy=0.2),
        make_report(
            2,
            golden_sample_size=0,
            golden_accuracy=None,
        ),
        make_report(3, golden_accuracy=0.8),
    ]

    result = prepare_cohort_features(reports)

    # Golden failure rates are 0.8 and 0.2.
    # The missing worker receives their median: 0.5.
    assert result["matrix"][0, 0] == pytest.approx(0.8)
    assert result["matrix"][1, 0] == pytest.approx(0.5)
    assert result["matrix"][2, 0] == pytest.approx(0.2)

    assert result["matrix"][:, 1].tolist() == [1, 0, 1]


def test_missing_reputation_evidence_is_median_imputed_and_flagged():
    reports = [
        make_report(1, reputation_rejection_rate=0.2),
        make_report(
            2,
            accepted_outcomes=0,
            rejected_outcomes=0,
            reputation_rejection_rate=None,
        ),
        make_report(3, reputation_rejection_rate=0.6),
    ]

    result = prepare_cohort_features(reports)

    assert result["matrix"][0, 2] == pytest.approx(0.2)
    assert result["matrix"][1, 2] == pytest.approx(0.4)
    assert result["matrix"][2, 2] == pytest.approx(0.6)

    assert result["matrix"][:, 3].tolist() == [1, 0, 1]


def test_missing_evidence_for_entire_cohort_uses_neutral_imputation():
    reports = [
        make_report(
            1,
            golden_sample_size=0,
            golden_accuracy=None,
            accepted_outcomes=0,
            rejected_outcomes=0,
            reputation_rejection_rate=None,
        ),
        make_report(
            2,
            golden_sample_size=0,
            golden_accuracy=None,
            accepted_outcomes=0,
            rejected_outcomes=0,
            reputation_rejection_rate=None,
        ),
    ]

    result = prepare_cohort_features(reports)

    assert result["matrix"][:, 0].tolist() == [0.5, 0.5]
    assert result["matrix"][:, 1].tolist() == [0, 0]
    assert result["matrix"][:, 2].tolist() == [0.5, 0.5]
    assert result["matrix"][:, 3].tolist() == [0, 0]


def test_empty_cohort_returns_empty_matrix():
    result = prepare_cohort_features([])

    assert result["worker_ids"] == ()
    assert result["matrix"].shape == (0, len(FEATURE_NAMES))
    assert result["excluded"] == {}


@pytest.mark.parametrize(
    "reports",
    [
        "invalid",
        {"worker_id": 1},
        [None],
        [{"worker_id": 1}],
        [make_report(1), make_report(1)],
        [{**make_report(0)}],
        [{**make_report(1), "sample_size": True}],
    ],
)
def test_invalid_reports_are_rejected(reports):
    with pytest.raises(ValueError):
        prepare_cohort_features(reports)


@pytest.mark.parametrize(
    "overrides",
    [
        {"invalid_rate": None},
        {"invalid_rate": 1.1},
        {"invalid_rate": -0.1},
        {"invalid_rate": True},
        {"submission_rate": float("nan")},
        {"execution_count": True},
        {"golden_sample_size": -1},
        {"accepted_outcomes": 1.5},
    ],
)
def test_invalid_feature_values_are_rejected(overrides):
    report = make_report(1)
    report["features"].update(overrides)

    with pytest.raises(ValueError):
        prepare_cohort_features([report])


@pytest.mark.parametrize(
    "options",
    [
        {"min_execution_samples": 0},
        {"min_execution_samples": True},
        {"min_golden_samples": -1},
        {"min_reputation_samples": 1.5},
    ],
)
def test_invalid_minimum_sample_configuration_is_rejected(options):
    with pytest.raises(ValueError):
        prepare_cohort_features([make_report(1)], **options)


def test_feature_matrix_does_not_contain_missing_values():
    reports = [
        make_report(1),
        make_report(
            2,
            golden_sample_size=0,
            golden_accuracy=None,
            accepted_outcomes=0,
            rejected_outcomes=0,
            reputation_rejection_rate=None,
        ),
    ]

    result = prepare_cohort_features(reports)

    assert np.isfinite(result["matrix"]).all()


def test_excluded_worker_with_malformed_features_is_rejected():
    report = make_report(1, execution_count=5)
    report["features"]["invalid_rate"] = float("nan")

    with pytest.raises(ValueError, match="invalid_rate"):
        prepare_cohort_features([report])


@pytest.mark.parametrize(
    "field",
    ["golden_accuracy", "reputation_rejection_rate"],
)
def test_extremely_large_feature_rates_are_rejected(field):
    report = make_report(1)
    report["features"][field] = 10**10000

    with pytest.raises(ValueError, match=field):
        prepare_cohort_features([report])


def test_inconsistent_reputation_rate_is_rejected():
    report = make_report(
        1,
        accepted_outcomes=15,
        rejected_outcomes=5,
        reputation_rejection_rate=0.8,
    )

    with pytest.raises(ValueError, match="does not match"):
        prepare_cohort_features([report])


def test_valid_reputation_rate_with_small_sample_is_imputed():
    reports = [
        make_report(
            1,
            accepted_outcomes=1,
            rejected_outcomes=1,
            reputation_rejection_rate=0.5,
        ),
        make_report(2),
    ]

    result = prepare_cohort_features(reports)

    assert result["matrix"][0, 2] == pytest.approx(0.25)
    assert result["matrix"][0, 3] == 0
