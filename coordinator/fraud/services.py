"""Historical worker behavior feature extraction."""

from datetime import timedelta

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


def extract_worker_features(*, worker, window_days=30, now=None):
    """
    Extract historical behavior features for one worker.

    This function is read-only. It does not modify reputation,
    task status, credits, or worker status.
    """
    if worker.pk is None:
        raise ValueError("Worker must be saved before feature extraction.")

    if isinstance(window_days, bool) or not isinstance(window_days, int) or window_days < 1:
        raise ValueError("window_days must be a positive integer.")

    now = now or timezone.now()

    if not timezone.is_aware(now):
        raise ValueError("now must be timezone-aware.")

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

    This function is read-only. Anomaly detection is statistical evidence,
    not proof of fraud. It does not modify worker status, reputation,
    credits, tasks, or any other database records.
    """
    policy = policy or IsolationForestPolicy()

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
    workers = list(workers)
    policy = policy or IsolationForestPolicy()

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
