
"""Explainable baseline worker risk scoring."""

import math

from fraud.policies import DEFAULT_FRAUD_POLICY, FraudScoringPolicy


def _validate_rate(name, value):
    if value is None:
        return None

    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not 0 <= value <= 1
    ):
        raise ValueError(f"{name} must be a finite number between 0 and 1.")

    return float(value)


def _validate_count(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer.")

    return value


def _validate_policy(policy):
    if not isinstance(policy, FraudScoringPolicy):
        raise ValueError("policy must be a FraudScoringPolicy.")

    weights = (
        policy.golden_failure_weight,
        policy.rejection_rate_weight,
        policy.invalid_rate_weight,
    )

    for name, value in zip(
        (
            "golden_failure_weight",
            "rejection_rate_weight",
            "invalid_rate_weight",
        ),
        weights,
        strict=True,
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer.")

    if sum(weights) != 100:
        raise ValueError("Fraud scoring weights must total 100.")

    sample_fields = (
        "min_golden_samples",
        "min_reputation_samples",
        "min_execution_samples",
        "golden_confidence_samples",
        "reputation_confidence_samples",
        "execution_confidence_samples",
    )

    for name in sample_fields:
        value = getattr(policy, name)

        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer.")

    threshold_fields = (
        "medium_risk_threshold",
        "high_risk_threshold",
        "critical_risk_threshold",
    )

    thresholds = []

    for name in threshold_fields:
        value = getattr(policy, name)

        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 0 <= value <= 100
        ):
            raise ValueError(f"{name} must be an integer between 0 and 100.")

        thresholds.append(value)

    if thresholds != sorted(thresholds):
        raise ValueError("Risk thresholds must be in ascending order.")

    return policy


def _risk_level(score, policy):
    if score >= policy.critical_risk_threshold:
        return "CRITICAL"

    if score >= policy.high_risk_threshold:
        return "HIGH"

    if score >= policy.medium_risk_threshold:
        return "MEDIUM"

    return "LOW"


def calculate_worker_risk(features, policy=None):
    """
    Calculate an explainable risk score from extracted worker features.

    This function is pure: it does not modify workers, reputation,
    task instances, credits, or any database records.
    """
    if not isinstance(features, dict):
        raise ValueError("features must be a dictionary.")

    policy = _validate_policy(policy or DEFAULT_FRAUD_POLICY)

    golden_samples = _validate_count(
        "golden_sample_size",
        features.get("golden_sample_size", 0),
    )
    execution_count = _validate_count(
        "execution_count",
        features.get("execution_count", 0),
    )

    accepted = _validate_count(
        "accepted_outcomes",
        features.get("accepted_outcomes", 0),
    )
    rejected = _validate_count(
        "rejected_outcomes",
        features.get("rejected_outcomes", 0),
    )

    reputation_samples = accepted + rejected

    golden_accuracy = _validate_rate(
        "golden_accuracy",
        features.get("golden_accuracy"),
    )
    rejection_rate = _validate_rate(
        "reputation_rejection_rate",
        features.get("reputation_rejection_rate"),
    )
    invalid_rate = _validate_rate(
        "invalid_rate",
        features.get("invalid_rate"),
    )
    lease_failure_rate = _validate_rate(
        "lease_failure_rate",
        features.get("lease_failure_rate"),
    )

    score = 0.0
    confidence_points = 0.0
    reasons = []

    signals = (
        {
            "name": "golden_task_accuracy",
            "sample_size": golden_samples,
            "minimum": policy.min_golden_samples,
            "confidence_samples": policy.golden_confidence_samples,
            "weight": policy.golden_failure_weight,
            "failure_rate": (
                1 - golden_accuracy if golden_accuracy is not None else None
            ),
            "description": "Golden-task results disagree with trusted references",
        },
        {
            "name": "reputation_rejection_rate",
            "sample_size": reputation_samples,
            "minimum": policy.min_reputation_samples,
            "confidence_samples": policy.reputation_confidence_samples,
            "weight": policy.rejection_rate_weight,
            "failure_rate": rejection_rate,
            "description": "A high proportion of historical outcomes were rejected",
        },
        {
            "name": "invalid_execution_rate",
            "sample_size": execution_count,
            "minimum": policy.min_execution_samples,
            "confidence_samples": policy.execution_confidence_samples,
            "weight": policy.invalid_rate_weight,
            "failure_rate": invalid_rate,
            "description": "A high proportion of executions were marked invalid",
        },
    )

    for signal in signals:
        sample_size = signal["sample_size"]
        weight = signal["weight"]
        failure_rate = signal["failure_rate"]

        confidence_points += weight * min(
            sample_size / signal["confidence_samples"],
            1.0,
        )

        if sample_size < signal["minimum"] or failure_rate is None:
            reasons.append(
                f"Insufficient evidence for {signal['name']} "
                f"({sample_size} samples; {signal['minimum']} required)."
            )
            continue

        contribution = weight * failure_rate
        score += contribution

        if failure_rate > 0:
            reasons.append(
                f"{signal['description']}: "
                f"{failure_rate:.1%} failure rate "
                f"({contribution:.1f} risk points)."
            )

    # Lease failures are reported as reliability information only.
    if (
        execution_count >= policy.min_execution_samples
        and lease_failure_rate is not None
        and lease_failure_rate >= 0.5
    ):
        reasons.append(
            f"High lease failure rate ({lease_failure_rate:.1%}); "
            "this is a reliability signal, not a fraud-risk score component."
        )

    risk_score = min(100, max(0, math.floor(score + 0.5)))
    confidence = round(confidence_points / 100, 2)

    if not any(
        signal["sample_size"] >= signal["minimum"]
        and signal["failure_rate"] is not None
        for signal in signals
    ):
        reasons.insert(
            0,
            "Insufficient historical evidence for a reliable risk assessment.",
        )

    return {
        "risk_score": risk_score,
        "risk_level": _risk_level(risk_score, policy),
        "confidence": confidence,
        "sample_size": execution_count,
        "reasons": reasons,
    }
