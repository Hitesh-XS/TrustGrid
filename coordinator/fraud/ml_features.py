"""Prepare historical worker features for cohort anomaly detection."""

import math

import numpy as np

FEATURE_NAMES = (
    "golden_failure_rate",
    "golden_evidence_available",
    "reputation_rejection_rate",
    "reputation_evidence_available",
    "invalid_rate",
    "submission_rate",
)


def _validate_count(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer.")

    return value


def _validate_rate(name, value):
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number between 0 and 1.")

    try:
        finite = math.isfinite(float(value))
    except (OverflowError, TypeError, ValueError):
        finite = False

    if not finite or not 0 <= value <= 1:
        raise ValueError(f"{name} must be a number between 0 and 1.")

    return float(value)


def _validate_optional_rate(name, value):
    if value is None:
        return None

    return _validate_rate(name, value)


def _validate_minimum(name, value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer.")

    return value


def prepare_cohort_features(
    reports,
    *,
    min_execution_samples=10,
    min_golden_samples=5,
    min_reputation_samples=10,
):
    """
    Prepare a numerical feature matrix from worker feature reports.

    Workers with insufficient execution history are excluded.

    Missing golden-task and reputation evidence is median-imputed
    from available cohort observations. Separate indicator columns
    preserve whether that evidence was actually available.

    Returns worker IDs, feature names, matrix, and excluded workers.
    """
    min_execution_samples = _validate_minimum(
        "min_execution_samples",
        min_execution_samples,
    )
    min_golden_samples = _validate_minimum(
        "min_golden_samples",
        min_golden_samples,
    )
    min_reputation_samples = _validate_minimum(
        "min_reputation_samples",
        min_reputation_samples,
    )

    if isinstance(reports, (str, bytes, dict)):
        raise ValueError("reports must be an iterable of worker reports.")

    try:
        reports = list(reports)
    except TypeError as exc:
        raise ValueError("reports must be an iterable of worker reports.") from exc

    worker_ids = []
    excluded = {}
    prepared = []
    seen_worker_ids = set()

    for report in reports:
        if not isinstance(report, dict):
            raise ValueError("Each worker report must be a dictionary.")

        worker_id = report.get("worker_id")

        if isinstance(worker_id, bool) or not isinstance(worker_id, int) or worker_id < 1:
            raise ValueError("Each worker report must have a positive integer worker_id.")

        if worker_id in seen_worker_ids:
            raise ValueError(f"Duplicate worker_id: {worker_id}.")

        seen_worker_ids.add(worker_id)

        sample_size = _validate_count(
            "sample_size",
            report.get("sample_size"),
        )

        features = report.get("features")

        if not isinstance(features, dict):
            raise ValueError("Each report must contain a features dictionary.")

        execution_count = _validate_count(
            "execution_count",
            features.get("execution_count"),
        )

        if sample_size != execution_count:
            raise ValueError("sample_size must match execution_count.")

        # Validate all supplied evidence before deciding whether the
        # worker has enough execution history to enter the model.
        invalid_rate = _validate_rate(
            "invalid_rate",
            features.get("invalid_rate"),
        )
        submission_rate = _validate_rate(
            "submission_rate",
            features.get("submission_rate"),
        )

        golden_samples = _validate_count(
            "golden_sample_size",
            features.get("golden_sample_size"),
        )

        golden_accuracy = _validate_optional_rate(
            "golden_accuracy",
            features.get("golden_accuracy"),
        )

        accepted = _validate_count(
            "accepted_outcomes",
            features.get("accepted_outcomes"),
        )
        rejected = _validate_count(
            "rejected_outcomes",
            features.get("rejected_outcomes"),
        )

        reputation_samples = accepted + rejected

        reputation_rate = _validate_optional_rate(
            "reputation_rejection_rate",
            features.get("reputation_rejection_rate"),
        )

        if reputation_rate is not None and reputation_samples > 0:
            expected_rejection_rate = rejected / reputation_samples

            if not math.isclose(
                reputation_rate,
                expected_rejection_rate,
                rel_tol=1e-6,
                abs_tol=1e-9,
            ):
                raise ValueError("reputation_rejection_rate does not match reputation outcomes.")

        if execution_count < min_execution_samples:
            excluded[worker_id] = (
                f"Insufficient execution samples "
                f"({execution_count}; {min_execution_samples} required)."
            )
            continue

        golden_available = golden_samples >= min_golden_samples and golden_accuracy is not None

        golden_failure_rate = 1 - golden_accuracy if golden_available else None

        reputation_available = (
            reputation_samples >= min_reputation_samples and reputation_rate is not None
        )

        if not reputation_available:
            reputation_rate = None

        prepared.append(
            {
                "worker_id": worker_id,
                "golden_failure_rate": golden_failure_rate,
                "golden_evidence_available": int(golden_available),
                "reputation_rejection_rate": reputation_rate,
                "reputation_evidence_available": int(reputation_available),
                "invalid_rate": invalid_rate,
                "submission_rate": submission_rate,
            }
        )

    available_golden = [
        row["golden_failure_rate"] for row in prepared if row["golden_failure_rate"] is not None
    ]

    available_reputation = [
        row["reputation_rejection_rate"]
        for row in prepared
        if row["reputation_rejection_rate"] is not None
    ]

    golden_imputation = float(np.median(available_golden)) if available_golden else 0.5
    reputation_imputation = float(np.median(available_reputation)) if available_reputation else 0.5

    matrix_rows = []

    for row in prepared:
        worker_ids.append(row["worker_id"])

        matrix_rows.append(
            [
                (
                    row["golden_failure_rate"]
                    if row["golden_failure_rate"] is not None
                    else golden_imputation
                ),
                row["golden_evidence_available"],
                (
                    row["reputation_rejection_rate"]
                    if row["reputation_rejection_rate"] is not None
                    else reputation_imputation
                ),
                row["reputation_evidence_available"],
                row["invalid_rate"],
                row["submission_rate"],
            ]
        )

    matrix = np.asarray(
        matrix_rows,
        dtype=np.float64,
    ).reshape(
        len(matrix_rows),
        len(FEATURE_NAMES),
    )

    if not np.isfinite(matrix).all():
        raise ValueError("Prepared feature matrix contains non-finite values.")

    return {
        "worker_ids": tuple(worker_ids),
        "feature_names": FEATURE_NAMES,
        "matrix": matrix,
        "excluded": excluded,
    }
