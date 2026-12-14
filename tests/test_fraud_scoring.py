import pytest
from fraud.scoring import calculate_worker_risk


def test_empty_features_produce_low_risk_with_zero_confidence():
    result = calculate_worker_risk(
        {
            "execution_count": 0,
            "golden_sample_size": 0,
            "accepted_outcomes": 0,
            "rejected_outcomes": 0,
        }
    )

    assert result["risk_score"] == 0
    assert result["risk_level"] == "LOW"
    assert result["confidence"] == 0
    assert result["sample_size"] == 0
    assert any("Insufficient" in reason for reason in result["reasons"])


def test_golden_failure_contributes_to_risk_score():
    result = calculate_worker_risk(
        {
            "execution_count": 10,
            "golden_sample_size": 10,
            "golden_accuracy": 0.5,
            "accepted_outcomes": 10,
            "rejected_outcomes": 0,
            "reputation_rejection_rate": 0,
            "invalid_rate": 0,
        }
    )

    assert result["risk_score"] == 30
    assert result["risk_level"] == "MEDIUM"
    assert any("Golden-task" in reason for reason in result["reasons"])


def test_rejection_rate_contributes_to_risk_score():
    result = calculate_worker_risk(
        {
            "execution_count": 40,
            "golden_sample_size": 0,
            "accepted_outcomes": 20,
            "rejected_outcomes": 20,
            "reputation_rejection_rate": 0.5,
            "invalid_rate": 0,
        }
    )

    assert result["risk_score"] == 13
    assert result["risk_level"] == "LOW"


def test_invalid_execution_rate_contributes_to_risk_score():
    result = calculate_worker_risk(
        {
            "execution_count": 20,
            "golden_sample_size": 0,
            "accepted_outcomes": 10,
            "rejected_outcomes": 0,
            "reputation_rejection_rate": 0,
            "invalid_rate": 0.8,
        }
    )

    assert result["risk_score"] == 12
    assert result["risk_level"] == "LOW"


def test_multiple_signals_are_combined():
    result = calculate_worker_risk(
        {
            "execution_count": 20,
            "golden_sample_size": 10,
            "golden_accuracy": 0.5,
            "accepted_outcomes": 10,
            "rejected_outcomes": 10,
            "reputation_rejection_rate": 0.5,
            "invalid_rate": 0.5,
        }
    )

    # 30 golden + 12.5 rejection + 7.5 invalid = 50.
    assert result["risk_score"] == 50
    assert result["risk_level"] == "HIGH"


def test_insufficient_golden_sample_does_not_increase_score():
    result = calculate_worker_risk(
        {
            "execution_count": 4,
            "golden_sample_size": 2,
            "golden_accuracy": 0,
            "accepted_outcomes": 2,
            "rejected_outcomes": 2,
            "reputation_rejection_rate": 1,
            "invalid_rate": 1,
        }
    )

    assert result["risk_score"] == 0
    assert result["risk_level"] == "LOW"
    assert any("golden_task_accuracy" in reason for reason in result["reasons"])


def test_lease_failures_do_not_increase_fraud_risk():
    result = calculate_worker_risk(
        {
            "execution_count": 20,
            "golden_sample_size": 0,
            "accepted_outcomes": 20,
            "rejected_outcomes": 0,
            "reputation_rejection_rate": 0,
            "invalid_rate": 0,
            "lease_failure_rate": 0.8,
        }
    )

    assert result["risk_score"] == 0
    assert any("reliability signal" in reason for reason in result["reasons"])


@pytest.mark.parametrize(
    ("score", "expected_level"),
    [
        (0, "LOW"),
        (19, "LOW"),
        (20, "MEDIUM"),
        (39, "MEDIUM"),
        (40, "HIGH"),
        (69, "HIGH"),
        (70, "CRITICAL"),
        (100, "CRITICAL"),
    ],
)
def test_risk_level_thresholds(score, expected_level):
    from fraud.policies import DEFAULT_FRAUD_POLICY
    from fraud.scoring import _risk_level

    assert _risk_level(score, DEFAULT_FRAUD_POLICY) == expected_level


@pytest.mark.parametrize(
    "invalid_rate",
    [-0.1, 1.1, True, "0.5"],
)
def test_invalid_rate_values_are_rejected(invalid_rate):
    with pytest.raises(ValueError, match="invalid_rate"):
        calculate_worker_risk(
            {
                "execution_count": 20,
                "golden_sample_size": 0,
                "accepted_outcomes": 10,
                "rejected_outcomes": 0,
                "invalid_rate": invalid_rate,
            }
        )


def test_negative_execution_count_is_rejected():
    with pytest.raises(ValueError, match="execution_count"):
        calculate_worker_risk(
            {
                "execution_count": -1,
            }
        )


def test_confidence_increases_with_more_samples():
    small_sample = calculate_worker_risk(
        {
            "execution_count": 10,
            "golden_sample_size": 10,
            "golden_accuracy": 0.9,
            "accepted_outcomes": 10,
            "rejected_outcomes": 0,
            "reputation_rejection_rate": 0,
            "invalid_rate": 0,
        }
    )

    large_sample = calculate_worker_risk(
        {
            "execution_count": 40,
            "golden_sample_size": 40,
            "golden_accuracy": 0.9,
            "accepted_outcomes": 40,
            "rejected_outcomes": 0,
            "reputation_rejection_rate": 0,
            "invalid_rate": 0,
        }
    )

    assert large_sample["confidence"] > small_sample["confidence"]


def test_scoring_does_not_modify_input_features():
    features = {
        "execution_count": 20,
        "golden_sample_size": 10,
        "golden_accuracy": 0.9,
        "accepted_outcomes": 10,
        "rejected_outcomes": 0,
        "reputation_rejection_rate": 0,
        "invalid_rate": 0,
    }

    original = features.copy()

    calculate_worker_risk(features)

    assert features == original


@pytest.mark.parametrize(
    "invalid_rate",
    [float("nan"), float("inf"), float("-inf")],
)
def test_non_finite_rates_are_rejected(invalid_rate):
    with pytest.raises(ValueError, match="finite number"):
        calculate_worker_risk(
            {
                "execution_count": 20,
                "invalid_rate": invalid_rate,
            }
        )


def test_non_finite_lease_failure_rate_is_rejected():
    with pytest.raises(ValueError, match="lease_failure_rate"):
        calculate_worker_risk(
            {
                "execution_count": 20,
                "lease_failure_rate": float("nan"),
            }
        )


@pytest.mark.parametrize(
    "policy_changes",
    [
        {"golden_failure_weight": -1},
        {"golden_failure_weight": 50},
        {"min_execution_samples": 0},
        {"execution_confidence_samples": True},
        {"medium_risk_threshold": 101},
        {"high_risk_threshold": 20, "medium_risk_threshold": 40},
        {"critical_risk_threshold": 30, "high_risk_threshold": 40},
    ],
)
def test_invalid_scoring_policy_is_rejected(policy_changes):
    from dataclasses import replace

    from fraud.policies import DEFAULT_FRAUD_POLICY

    policy = replace(DEFAULT_FRAUD_POLICY, **policy_changes)

    with pytest.raises(ValueError):
        calculate_worker_risk({}, policy=policy)


def test_scoring_rejects_wrong_policy_type():
    with pytest.raises(ValueError, match="FraudScoringPolicy"):
        calculate_worker_risk({}, policy={})
