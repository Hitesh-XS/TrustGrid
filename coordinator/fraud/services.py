"""Historical worker behavior feature extraction."""

from datetime import timedelta

from accounts.models import Worker
from django.db import transaction
from django.utils import timezone
from reputation.models import ReputationEvent
from scheduler.models import TaskInstance
from validation.engine import results_agree
from validation.models import GoldenTaskAssignment

from fraud.anomaly import detect_cohort_anomalies
from fraud.persistence import save_worker_risk_assessment
from fraud.policies import IsolationForestPolicy
from fraud.scoring import calculate_worker_risk


def _validate_window(window_days, now):
    if isinstance(window_days, bool) or not isinstance(window_days, int) or window_days < 1:
        raise ValueError("window_days must be a positive integer.")

    if now is not None and not timezone.is_aware(now):
        raise ValueError("now must be timezone-aware.")


def _get_persisted_worker(worker):
    if worker is None or getattr(worker, "pk", None) is None:
        raise ValueError("Worker must be saved before feature extraction.")

    persisted_worker = Worker.objects.filter(pk=worker.pk).first()

    if persisted_worker is None:
        raise ValueError("Worker does not exist.")

    return persisted_worker


def _validate_cohort_workers(workers):
    workers = list(workers)
    persisted_workers = [_get_persisted_worker(worker) for worker in workers]

    worker_ids = [worker.pk for worker in persisted_workers]

    if len(worker_ids) != len(set(worker_ids)):
        raise ValueError("Cohort cannot contain duplicate workers.")

    return persisted_workers


def extract_worker_features(*, worker, window_days=30, now=None):
    """
    Extract historical behavior features for one worker.

    This function is read-only. It does not modify reputation,
    task status, credits, or worker status.
    """
    worker = _get_persisted_worker(worker)
    _validate_window(window_days, now)

    now = timezone.now() if now is None else now
    cutoff = now - timedelta(days=window_days)

    instances = TaskInstance.objects.filter(
        worker=worker,
        created_at__gte=cutoff,
        created_at__lte=now,
    )

    execution_count = instances.count()

    submitted_count = instances.filter(
        submitted_at__isnull=False,
    ).count()

    invalid_count = instances.filter(
        status=TaskInstance.Status.INVALID,
    ).count()

    expired_count = instances.filter(
        status=TaskInstance.Status.EXPIRED,
    ).count()

    # Golden assignments are evaluated independently from ordinary
    # quorum disagreement. Only completed assignments with submitted
    # results are included in the accuracy denominator.
    golden_assignments = GoldenTaskAssignment.objects.select_related(
        "golden_task",
        "task_instance",
    ).filter(
        worker=worker,
        status=GoldenTaskAssignment.Status.COMPLETED,
        assigned_at__gte=cutoff,
        assigned_at__lte=now,
        task_instance__submitted_at__isnull=False,
        task_instance__result_payload__isnull=False,
    )

    golden_sample_size = 0
    golden_correct_count = 0

    for assignment in golden_assignments:
        golden_sample_size += 1

        if results_agree(
            assignment.task_instance.result_payload,
            assignment.golden_task.reference_result,
        ):
            golden_correct_count += 1

    reputation_events = ReputationEvent.objects.filter(
        worker=worker,
        created_at__gte=cutoff,
        created_at__lte=now,
    )

    accepted_outcomes = reputation_events.filter(
        outcome=ReputationEvent.Outcome.ACCEPTED,
    ).count()

    rejected_outcomes = reputation_events.filter(
        outcome=ReputationEvent.Outcome.REJECTED,
    ).count()

    outcome_count = accepted_outcomes + rejected_outcomes

    features = {
        "execution_count": execution_count,
        "submitted_count": submitted_count,
        "invalid_count": invalid_count,
        "expired_count": expired_count,
        "invalid_rate": (invalid_count / execution_count if execution_count else None),
        "lease_failure_rate": (expired_count / execution_count if execution_count else None),
        "submission_rate": (submitted_count / execution_count if execution_count else None),
        "golden_sample_size": golden_sample_size,
        "golden_correct_count": golden_correct_count,
        "golden_accuracy": (
            golden_correct_count / golden_sample_size if golden_sample_size else None
        ),
        "accepted_outcomes": accepted_outcomes,
        "rejected_outcomes": rejected_outcomes,
        "reputation_rejection_rate": (rejected_outcomes / outcome_count if outcome_count else None),
    }

    return {
        "worker_id": worker.pk,
        "window_days": window_days,
        "sample_size": execution_count,
        "features": features,
    }


def assess_worker_risk(*, worker, window_days=30, now=None):
    """
    Extract worker behavior and calculate an explainable risk assessment.

    This function is read-only. It does not modify worker status,
    reputation, credits, tasks, or any other database records.
    """
    feature_report = extract_worker_features(
        worker=worker,
        window_days=window_days,
        now=now,
    )

    assessment = calculate_worker_risk(feature_report["features"])

    return {
        "worker_id": feature_report["worker_id"],
        "window_days": feature_report["window_days"],
        "sample_size": feature_report["sample_size"],
        "features": feature_report["features"],
        "assessment": assessment,
    }


def assess_worker_cohort_anomalies(
    *,
    workers,
    window_days=30,
    now=None,
    policy=None,
):
    """
    Extract historical features and detect anomalies across a worker cohort.

    Anomaly detection is statistical evidence, not proof of fraud.
    This function does not modify worker or accounting records.
    """
    _validate_window(window_days, now)
    workers = _validate_cohort_workers(workers)

    if policy is None:
        policy = IsolationForestPolicy()

    if not isinstance(policy, IsolationForestPolicy):
        raise ValueError("policy must be an IsolationForestPolicy.")

    reports = [
        extract_worker_features(
            worker=worker,
            window_days=window_days,
            now=now,
        )
        for worker in workers
    ]

    detection = detect_cohort_anomalies(
        reports,
        policy=policy,
    )

    return {
        "window_days": window_days,
        "detection": detection,
    }


def persist_worker_risk_assessment(
    *,
    worker,
    window_days=30,
    now=None,
    model_version="baseline-v1",
):
    """
    Calculate and persist one worker's baseline risk assessment.

    Every call creates a new historical record.
    """
    report = assess_worker_risk(
        worker=worker,
        window_days=window_days,
        now=now,
    )

    return save_worker_risk_assessment(
        worker=worker,
        baseline=report["assessment"],
        features=report["features"],
        sample_size=report["sample_size"],
        model_version=model_version,
    )


@transaction.atomic
def persist_worker_cohort_assessments(
    *,
    workers,
    window_days=30,
    now=None,
    policy=None,
    baseline_model_version="baseline-v1",
):
    """
    Calculate and persist baseline and available ML assessments for a cohort.

    Workers excluded from anomaly detection still receive baseline
    assessments. Their anomaly fields remain NULL.
    """
    _validate_window(window_days, now)
    workers = _validate_cohort_workers(workers)

    if policy is None:
        policy = IsolationForestPolicy()

    if not isinstance(policy, IsolationForestPolicy):
        raise ValueError("policy must be an IsolationForestPolicy.")

    if not isinstance(baseline_model_version, str) or not baseline_model_version.strip():
        raise ValueError("baseline_model_version must be a non-empty string.")

    baseline_model_version = baseline_model_version.strip()

    reports = [
        extract_worker_features(
            worker=worker,
            window_days=window_days,
            now=now,
        )
        for worker in workers
    ]

    detection = detect_cohort_anomalies(
        reports,
        policy=policy,
    )

    anomaly_by_worker = {item["worker_id"]: item for item in detection["assessments"]}

    workers_by_id = {worker.pk: worker for worker in workers}

    model_version = f"{baseline_model_version}+{detection['model_version']}"

    if len(model_version) > 100:
        raise ValueError("Combined model version cannot exceed 100 characters.")

    saved_assessments = []

    for report in reports:
        worker_id = report["worker_id"]
        baseline = calculate_worker_risk(report["features"])

        saved = save_worker_risk_assessment(
            worker=workers_by_id[worker_id],
            baseline=baseline,
            features=report["features"],
            sample_size=report["sample_size"],
            model_version=model_version,
            anomaly=anomaly_by_worker.get(worker_id),
        )

        saved_assessments.append(saved)

    return {
        "window_days": window_days,
        "detection": detection,
        "assessments": saved_assessments,
    }
