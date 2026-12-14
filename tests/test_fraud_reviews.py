import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from fraud.models import WorkerRiskAssessment, WorkerRiskReview
from fraud.persistence import save_worker_risk_assessment
from fraud.reviews import record_worker_risk_review


@pytest.fixture
def reviewer(db):
    User = get_user_model()
    return User.objects.create_user(
        username="risk-reviewer",
        password="test-password",
        is_staff=True,
        is_active=True,
    )


@pytest.fixture
def assessment(tg_worker):
    worker, _ = tg_worker

    return save_worker_risk_assessment(
        worker=worker,
        baseline={
            "risk_score": 35,
            "risk_level": "MEDIUM",
            "confidence": 0.75,
            "reasons": ["Elevated rejection rate."],
        },
        features={
            "execution_count": 20,
            "invalid_rate": 0.2,
        },
        sample_size=20,
        model_version="baseline-v1",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "decision",
    [
        WorkerRiskReview.Decision.CONFIRMED,
        WorkerRiskReview.Decision.DISMISSED,
        WorkerRiskReview.Decision.MONITORING,
    ],
)
def test_record_valid_risk_review(assessment, reviewer, decision):
    review = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=decision,
        notes="Coordinator reviewed the evidence.",
    )

    assert review.pk is not None
    assert review.assessment_id == assessment.pk
    assert review.reviewer_id == reviewer.pk
    assert review.decision == decision
    assert review.notes == "Coordinator reviewed the evidence."


@pytest.mark.django_db
@pytest.mark.parametrize(
    "decision",
    [
        "PENDING",
        "UNKNOWN",
        "",
        None,
        True,
        123,
    ],
)
def test_invalid_review_decision_is_rejected(
    assessment,
    reviewer,
    decision,
):
    with pytest.raises(ValidationError):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=decision,
        )

    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_review_notes_must_be_string(assessment, reviewer):
    with pytest.raises(ValidationError):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=WorkerRiskReview.Decision.CONFIRMED,
            notes={"invalid": "notes"},
        )

    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_review_can_have_empty_notes(assessment, reviewer):
    review = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.MONITORING,
    )

    assert review.notes == ""


@pytest.mark.django_db
def test_multiple_reviews_preserve_history(assessment, reviewer):
    first = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.MONITORING,
        notes="Continue monitoring.",
    )

    second = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.CONFIRMED,
        notes="Risk concern confirmed.",
    )

    assert first.pk != second.pk
    assert (
        WorkerRiskReview.objects.filter(
            assessment=assessment,
        ).count()
        == 2
    )

    first.refresh_from_db()
    assert first.decision == WorkerRiskReview.Decision.MONITORING
    assert first.notes == "Continue monitoring."
    assert second.decision == WorkerRiskReview.Decision.CONFIRMED


@pytest.mark.django_db
def test_review_does_not_modify_assessment(assessment, reviewer):
    original_score = assessment.risk_score
    original_level = assessment.risk_level
    original_features = assessment.features
    original_reasons = assessment.reasons

    record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.CONFIRMED,
        notes="Reviewed.",
    )

    assessment.refresh_from_db()

    assert assessment.risk_score == original_score
    assert assessment.risk_level == original_level
    assert assessment.features == original_features
    assert assessment.reasons == original_reasons


@pytest.mark.django_db
def test_unsaved_assessment_is_rejected(reviewer):
    assessment = WorkerRiskAssessment()

    with pytest.raises(ValidationError):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=WorkerRiskReview.Decision.CONFIRMED,
        )

    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_nonexistent_assessment_is_rejected(reviewer):
    assessment = WorkerRiskAssessment(pk=999999)

    with pytest.raises(ValidationError):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=WorkerRiskReview.Decision.CONFIRMED,
        )

    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_unsaved_reviewer_is_rejected(assessment):
    User = get_user_model()
    reviewer = User(username="unsaved-reviewer")

    with pytest.raises(ValidationError):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=WorkerRiskReview.Decision.CONFIRMED,
        )

    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_nonexistent_reviewer_is_rejected(assessment):
    User = get_user_model()
    reviewer = User(pk=999999, username="missing-reviewer")

    with pytest.raises(ValidationError):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=WorkerRiskReview.Decision.CONFIRMED,
        )

    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_review_does_not_modify_worker(tg_worker, assessment, reviewer):
    worker, _ = tg_worker

    original_status = worker.status
    original_last_seen = worker.last_seen_at

    record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.CONFIRMED,
        notes="Reviewed.",
    )

    worker.refresh_from_db()

    assert worker.status == original_status
    assert worker.last_seen_at == original_last_seen


@pytest.mark.django_db
def test_database_rejects_bulk_review_update(assessment, reviewer):
    review = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.MONITORING,
        notes="Original review.",
    )

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            WorkerRiskReview.objects.filter(pk=review.pk).update(
                notes="Modified review.",
            )

    review.refresh_from_db()
    assert review.notes == "Original review."
    assert review.decision == WorkerRiskReview.Decision.MONITORING


@pytest.mark.django_db
def test_database_rejects_bulk_review_delete(assessment, reviewer):
    review = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.CONFIRMED,
        notes="Preserve this review.",
    )

    with pytest.raises(IntegrityError):
        with transaction.atomic():
            WorkerRiskReview.objects.filter(pk=review.pk).delete()

    assert WorkerRiskReview.objects.filter(pk=review.pk).exists()

    review.refresh_from_db()
    assert review.notes == "Preserve this review."


@pytest.mark.django_db
def test_database_allows_new_immutable_reviews(assessment, reviewer):
    first = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.MONITORING,
        notes="First review.",
    )

    second = record_worker_risk_review(
        assessment=assessment,
        reviewer=reviewer,
        decision=WorkerRiskReview.Decision.CONFIRMED,
        notes="Second review.",
    )

    assert first.pk != second.pk
    assert (
        WorkerRiskReview.objects.filter(
            assessment=assessment,
        ).count()
        == 2
    )


@pytest.mark.django_db
def test_non_staff_user_cannot_record_risk_review(assessment, db):
    User = get_user_model()
    reviewer = User.objects.create_user(
        username="non-staff-reviewer",
        password="test-password",
        is_staff=False,
        is_active=True,
    )

    with pytest.raises(ValidationError, match="active staff"):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=WorkerRiskReview.Decision.CONFIRMED,
        )

    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_inactive_staff_user_cannot_record_risk_review(assessment, db):
    User = get_user_model()
    reviewer = User.objects.create_user(
        username="inactive-staff-reviewer",
        password="test-password",
        is_staff=True,
        is_active=False,
    )

    with pytest.raises(ValidationError, match="active staff"):
        record_worker_risk_review(
            assessment=assessment,
            reviewer=reviewer,
            decision=WorkerRiskReview.Decision.CONFIRMED,
        )

    assert WorkerRiskReview.objects.count() == 0
