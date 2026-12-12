
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction

from fraud.models import WorkerRiskAssessment, WorkerRiskReview


@transaction.atomic
def record_worker_risk_review(
    *,
    assessment,
    reviewer,
    decision,
    notes="",
):
    """
    Record an immutable coordinator review of a worker risk assessment.

    Multiple reviews are allowed. Previous decisions are never overwritten.
    This service does not modify worker reputation, credits, or status.
    """
    if assessment.pk is None:
        raise ValidationError("Assessment must be saved before review.")

    locked_assessment = (
        WorkerRiskAssessment.objects.select_for_update()
        .filter(pk=assessment.pk)
        .first()
    )

    if locked_assessment is None:
        raise ValidationError("Risk assessment does not exist.")

    if reviewer.pk is None:
        raise ValidationError("Reviewer must be saved before review.")

    User = get_user_model()

    if not User.objects.filter(pk=reviewer.pk).exists():
        raise ValidationError("Reviewer does not exist.")

    valid_decisions = {
        value for value, _ in WorkerRiskReview.Decision.choices
    }

    if decision not in valid_decisions:
        raise ValidationError("Invalid risk review decision.")

    if not isinstance(notes, str):
        raise ValidationError("Review notes must be a string.")

    return WorkerRiskReview.objects.create(
        assessment=locked_assessment,
        reviewer=reviewer,
        decision=decision,
        notes=notes,
    )
