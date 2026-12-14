import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from fraud.models import WorkerRiskReview
from fraud.persistence import save_worker_risk_assessment
from fraud.reviews import record_worker_risk_review
from reputation.models import ReputationEvent, WorkerReputation
from rest_framework.test import APIClient


@pytest.fixture
def admin_user(db):
    User = get_user_model()
    return User.objects.create_user(
        username="fraud-admin",
        password="test-password",
        is_staff=True,
    )


@pytest.fixture
def regular_user(db):
    User = get_user_model()
    return User.objects.create_user(
        username="regular-user",
        password="test-password",
        is_staff=False,
    )


@pytest.fixture
def admin_client(admin_user):
    client = APIClient()
    client.force_authenticate(user=admin_user)
    return client


@pytest.fixture
def regular_client(regular_user):
    client = APIClient()
    client.force_authenticate(user=regular_user)
    return client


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
def test_admin_can_list_assessments(admin_client, assessment):
    response = admin_client.get(
        reverse("fraud-assessment-list"),
    )

    assert response.status_code == 200
    assert len(response.data) == 1
    assert response.data[0]["id"] == assessment.pk
    assert response.data[0]["risk_level"] == "MEDIUM"


@pytest.mark.django_db
def test_admin_can_filter_assessments_by_risk_level(
    admin_client,
    assessment,
):
    worker = assessment.worker

    high_assessment = save_worker_risk_assessment(
        worker=worker,
        baseline={
            "risk_score": 65,
            "risk_level": "HIGH",
            "confidence": 0.9,
            "reasons": ["Repeated failures."],
        },
        features={"execution_count": 30},
        sample_size=30,
        model_version="baseline-v1",
    )

    response = admin_client.get(
        reverse("fraud-assessment-list"),
        {"risk_level": "HIGH"},
    )

    assert response.status_code == 200
    assert len(response.data) == 1
    assert response.data[0]["id"] == high_assessment.pk


@pytest.mark.django_db
def test_admin_can_filter_assessments_by_worker(
    admin_client,
    assessment,
):
    response = admin_client.get(
        reverse("fraud-assessment-list"),
        {"worker_id": assessment.worker_id},
    )

    assert response.status_code == 200
    assert len(response.data) == 1
    assert response.data[0]["worker_id"] == assessment.worker_id


@pytest.mark.django_db
def test_invalid_risk_level_filter_returns_400(admin_client):
    response = admin_client.get(
        reverse("fraud-assessment-list"),
        {"risk_level": "UNKNOWN"},
    )

    assert response.status_code == 400


@pytest.mark.django_db
@pytest.mark.parametrize(
    "worker_id",
    ["invalid", "0", "-1"],
)
def test_invalid_worker_filter_returns_400(admin_client, worker_id):
    response = admin_client.get(
        reverse("fraud-assessment-list"),
        {"worker_id": worker_id},
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_admin_can_view_assessment_detail(
    admin_client,
    assessment,
):
    response = admin_client.get(
        reverse(
            "fraud-assessment-detail",
            args=[assessment.pk],
        ),
    )

    assert response.status_code == 200
    assert response.data["id"] == assessment.pk
    assert response.data["worker_id"] == assessment.worker_id
    assert response.data["features"] == assessment.features
    assert response.data["reasons"] == assessment.reasons
    assert response.data["reviews"] == []


@pytest.mark.django_db
def test_assessment_detail_includes_review_history(
    admin_client,
    assessment,
    admin_user,
):
    record_worker_risk_review(
        assessment=assessment,
        reviewer=admin_user,
        decision=WorkerRiskReview.Decision.CONFIRMED,
        notes="Evidence reviewed.",
    )

    response = admin_client.get(
        reverse(
            "fraud-assessment-detail",
            args=[assessment.pk],
        ),
    )

    assert response.status_code == 200
    assert len(response.data["reviews"]) == 1
    assert response.data["reviews"][0]["decision"] == "CONFIRMED"
    assert response.data["reviews"][0]["reviewer_id"] == admin_user.pk


@pytest.mark.django_db
def test_missing_assessment_returns_404(admin_client):
    response = admin_client.get(
        reverse(
            "fraud-assessment-detail",
            args=[999999],
        ),
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_admin_can_create_risk_review(
    admin_client,
    admin_user,
    assessment,
):
    response = admin_client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "CONFIRMED",
            "notes": "Coordinator confirmed the risk concern.",
        },
        format="json",
    )

    assert response.status_code == 201
    assert response.data["decision"] == "CONFIRMED"
    assert response.data["reviewer_id"] == admin_user.pk

    review = WorkerRiskReview.objects.get(
        assessment=assessment,
    )

    assert review.reviewer_id == admin_user.pk
    assert review.notes == "Coordinator confirmed the risk concern."


@pytest.mark.django_db
def test_client_cannot_forge_risk_review_reviewer(
    admin_client,
    admin_user,
    assessment,
):
    User = get_user_model()
    another_user = User.objects.create_user(
        username="forged-reviewer",
        password="test-password",
    )

    response = admin_client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "CONFIRMED",
            "notes": "Reviewer identity must come from authentication.",
            "reviewer_id": another_user.pk,
        },
        format="json",
    )

    assert response.status_code == 201
    assert response.data["reviewer_id"] == admin_user.pk

    review = WorkerRiskReview.objects.get(assessment=assessment)
    assert review.reviewer_id == admin_user.pk
    assert review.reviewer_id != another_user.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    "decision",
    [
        "PENDING",
        "UNKNOWN",
        "",
    ],
)
def test_invalid_review_decision_returns_400(
    admin_client,
    assessment,
    decision,
):
    response = admin_client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {"decision": decision},
        format="json",
    )

    assert response.status_code == 400
    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_review_notes_must_be_string_through_api(
    admin_client,
    assessment,
):
    response = admin_client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "MONITORING",
            "notes": {"unexpected": "object"},
        },
        format="json",
    )

    assert response.status_code == 400
    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_review_creation_preserves_previous_reviews(
    admin_client,
    admin_user,
    assessment,
):
    first = record_worker_risk_review(
        assessment=assessment,
        reviewer=admin_user,
        decision=WorkerRiskReview.Decision.MONITORING,
        notes="Initial review.",
    )

    response = admin_client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "DISMISSED",
            "notes": "Concern dismissed after investigation.",
        },
        format="json",
    )

    assert response.status_code == 201
    assert (
        WorkerRiskReview.objects.filter(
            assessment=assessment,
        ).count()
        == 2
    )

    first.refresh_from_db()
    assert first.decision == WorkerRiskReview.Decision.MONITORING


@pytest.mark.django_db
def test_missing_assessment_review_returns_404(admin_client):
    response = admin_client.post(
        reverse(
            "fraud-review-create",
            args=[999999],
        ),
        {
            "decision": "CONFIRMED",
            "notes": "Test.",
        },
        format="json",
    )

    assert response.status_code == 404
    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_regular_user_cannot_list_assessments(
    regular_client,
    assessment,
):
    response = regular_client.get(
        reverse("fraud-assessment-list"),
    )

    assert response.status_code == 403


@pytest.mark.django_db
def test_regular_user_cannot_view_assessment(
    regular_client,
    assessment,
):
    response = regular_client.get(
        reverse(
            "fraud-assessment-detail",
            args=[assessment.pk],
        ),
    )

    assert response.status_code == 403


@pytest.mark.django_db
def test_regular_user_cannot_create_review(
    regular_client,
    assessment,
):
    response = regular_client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "CONFIRMED",
            "notes": "Unauthorized review.",
        },
        format="json",
    )

    assert response.status_code == 403
    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_unauthenticated_user_cannot_access_fraud_api(assessment):
    client = APIClient()

    response = client.get(
        reverse("fraud-assessment-list"),
    )

    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_review_api_does_not_modify_worker_or_reputation(
    admin_client,
    assessment,
):
    worker = assessment.worker

    original_status = worker.status
    original_last_seen = worker.last_seen_at

    reputation, _ = WorkerReputation.objects.get_or_create(
        worker=worker,
    )

    original_score = reputation.score
    original_accepted = reputation.accepted_tasks
    original_rejected = reputation.rejected_tasks

    original_events = ReputationEvent.objects.filter(
        worker=worker,
    ).count()

    response = admin_client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "CONFIRMED",
            "notes": "Review completed.",
        },
        format="json",
    )

    assert response.status_code == 201

    worker.refresh_from_db()
    reputation.refresh_from_db()

    assert worker.status == original_status
    assert worker.last_seen_at == original_last_seen
    assert reputation.score == original_score
    assert reputation.accepted_tasks == original_accepted
    assert reputation.rejected_tasks == original_rejected

    assert ReputationEvent.objects.filter(worker=worker).count() == original_events


@pytest.mark.django_db
def test_unauthenticated_user_cannot_create_risk_review(assessment):
    client = APIClient()

    response = client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "CONFIRMED",
            "notes": "Unauthorized review.",
        },
        format="json",
    )

    assert response.status_code in (401, 403)
    assert WorkerRiskReview.objects.count() == 0


@pytest.mark.django_db
def test_session_authenticated_admin_requires_csrf(admin_user, assessment):
    client = APIClient(enforce_csrf_checks=True)

    assert client.login(
        username="fraud-admin",
        password="test-password",
    )

    response = client.post(
        reverse(
            "fraud-review-create",
            args=[assessment.pk],
        ),
        {
            "decision": "CONFIRMED",
            "notes": "CSRF protection test.",
        },
        format="json",
    )

    assert response.status_code == 403
    assert WorkerRiskReview.objects.count() == 0
