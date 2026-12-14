"""Unsupervised cohort anomaly detection using Isolation Forest."""

import math

from sklearn.ensemble import IsolationForest

from fraud.ml_features import prepare_cohort_features
from fraud.policies import IsolationForestPolicy


def _is_finite_number(value):
    try:
        return math.isfinite(float(value))
    except (OverflowError, TypeError, ValueError):
        return False


def _validate_policy(policy):
    if not isinstance(policy, IsolationForestPolicy):
        raise ValueError("policy must be an IsolationForestPolicy.")

    if (
        isinstance(policy.n_estimators, bool)
        or not isinstance(policy.n_estimators, int)
        or policy.n_estimators < 1
    ):
        raise ValueError("n_estimators must be a positive integer.")

    if (
        isinstance(policy.min_cohort_size, bool)
        or not isinstance(policy.min_cohort_size, int)
        or policy.min_cohort_size < 2
    ):
        raise ValueError("min_cohort_size must be an integer of at least 2.")

    if isinstance(policy.random_state, bool) or not isinstance(policy.random_state, int):
        raise ValueError("random_state must be an integer.")

    if policy.contamination != "auto":
        if (
            isinstance(policy.contamination, bool)
            or not isinstance(policy.contamination, (int, float))
            or not _is_finite_number(policy.contamination)
            or not 0 < policy.contamination <= 0.5
        ):
            raise ValueError("contamination must be 'auto' or a number in (0, 0.5].")

    if not isinstance(policy.model_version, str) or not policy.model_version.strip():
        raise ValueError("model_version must be a non-empty string.")

    for name in (
        "min_execution_samples",
        "min_golden_samples",
        "min_reputation_samples",
    ):
        value = getattr(policy, name)

        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer.")


def detect_cohort_anomalies(reports, policy=None):
    """
    Detect anomalous worker behavior across an eligible cohort.

    Higher anomaly_score values indicate more unusual behavior.
    An anomaly is a statistical observation, not proof of fraud.

    This function is read-only and does not persist model results.
    """
    if policy is None:
        policy = IsolationForestPolicy()

    _validate_policy(policy)

    cohort = prepare_cohort_features(
        reports,
        min_execution_samples=policy.min_execution_samples,
        min_golden_samples=policy.min_golden_samples,
        min_reputation_samples=policy.min_reputation_samples,
    )

    worker_ids = cohort["worker_ids"]
    cohort_size = len(worker_ids)

    result = {
        "status": "insufficient_data",
        "model": "IsolationForest",
        "model_version": policy.model_version,
        "cohort_size": cohort_size,
        "min_cohort_size": policy.min_cohort_size,
        "feature_names": cohort["feature_names"],
        "excluded": cohort["excluded"],
        "assessments": [],
    }

    if cohort_size < policy.min_cohort_size:
        return result

    model = IsolationForest(
        n_estimators=policy.n_estimators,
        contamination=policy.contamination,
        random_state=policy.random_state,
    )

    matrix = cohort["matrix"]
    model.fit(matrix)

    # Isolation Forest decision_function: lower means more anomalous.
    # Negating it makes higher anomaly_score mean more unusual.
    scores = -model.decision_function(matrix)
    predictions = model.predict(matrix)

    assessments = []

    for worker_id, score, prediction in zip(
        worker_ids,
        scores,
        predictions,
        strict=True,
    ):
        assessments.append(
            {
                "worker_id": worker_id,
                "anomaly_score": float(score),
                "is_anomaly": bool(prediction == -1),
                "interpretation": (
                    "Anomalous behavior detected; review recommended."
                    if prediction == -1
                    else "No anomaly detected by this model."
                ),
            }
        )

    result["status"] = "completed"
    result["assessments"] = assessments

    return result
