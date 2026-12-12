
import math

from django.core.exceptions import ValidationError
from django.db import transaction

from fraud.models import WorkerRiskAssessment


def _validate_integer(value, *, field, minimum, maximum=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be an integer.")

    if value < minimum or (maximum is not None and value > maximum):
        raise ValidationError(f"{field} is outside its permitted range.")


def _validate_probability(value, *, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{field} must be numeric.")

    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValidationError(f"{field} must be between 0 and 1.")


def _validate_json_value(value, *, field):
    if not isinstance(value, (dict, list)):
        raise ValidationError(f"{field} must be a JSON object or list.")

    def check(item):
        if item is None or isinstance(item, (str, bool, int)):
            return

        if isinstance(item, float):
            if not math.isfinite(item):
                raise ValidationError(f"{field} contains a non-finite number.")
            return

        if isinstance(item, list):
            for child in item:
                check(child)
            return

        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ValidationError(f"{field} contains a non-string key.")
                check(child)
            return

        raise ValidationError(f"{field} contains a non-JSON value.")

    check(value)


@transaction.atomic
def save_worker_risk_assessment(
    *,
    worker,
    baseline,
    features,
    sample_size,
    model_version,
    anomaly=None,
):
    """
    Persist one immutable historical worker risk assessment.

    Baseline scoring is mandatory. Anomaly detection is optional.
    This service never changes worker reputation, credits, or status.
    """
    if worker.pk is None:
        raise ValidationError("Worker must be saved before assessment.")

    if not isinstance(baseline, dict):
        raise ValidationError("baseline must be a dictionary.")

    if not isinstance(features, dict):
        raise ValidationError("features must be a dictionary.")

    _validate_integer(
        baseline.get("risk_score"),
        field="risk_score",
        minimum=0,
        maximum=100,
    )

    risk_level = baseline.get("risk_level")
    valid_levels = {choice for choice, _ in WorkerRiskAssessment.RiskLevel.choices}

    if risk_level not in valid_levels:
        raise ValidationError("Invalid risk_level.")

    _validate_probability(
        baseline.get("confidence"),
        field="confidence",
    )

    _validate_integer(
        sample_size,
        field="sample_size",
        minimum=0,
    )

    if not isinstance(model_version, str) or not model_version.strip():
        raise ValidationError("model_version must be a non-empty string.")

    if len(model_version) > 100:
        raise ValidationError("model_version cannot exceed 100 characters.")

    _validate_json_value(features, field="features")

    reasons = baseline.get("reasons")

    if not isinstance(reasons, list):
        raise ValidationError("baseline reasons must be a list.")

    _validate_json_value(reasons, field="reasons")

    anomaly_score = None
    is_anomaly = None

    if anomaly is not None:
        if not isinstance(anomaly, dict):
            raise ValidationError("anomaly must be a dictionary.")

        anomaly_score = anomaly.get("anomaly_score")

        if (
            isinstance(anomaly_score, bool)
            or not isinstance(anomaly_score, (int, float))
            or not math.isfinite(anomaly_score)
        ):
            raise ValidationError("anomaly_score must be a finite number.")

        is_anomaly = anomaly.get("is_anomaly")

        if not isinstance(is_anomaly, bool):
            raise ValidationError("is_anomaly must be a boolean.")

    return WorkerRiskAssessment.objects.create(
        worker=worker,
        risk_score=baseline["risk_score"],
        risk_level=risk_level,
        anomaly_score=anomaly_score,
        is_anomaly=is_anomaly,
        features=features,
        reasons=reasons,
        sample_size=sample_size,
        confidence=baseline["confidence"],
        model_version=model_version,
    )
