from contextlib import contextmanager

import pytest
from accounts.models import Worker
from accounts.services import create_worker
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from fraud.models import WorkerRiskReview
from fraud.persistence import save_worker_risk_assessment
from rest_framework.test import APIClient


@contextmanager
def isolated_throttles(rates):
    with override_settings(
        REST_FRAMEWORK={
            "DEFAULT_THROTTLE_CLASSES": [
                "accounts.throttling.TrustGridScopedRateThrottle",
            ],
            "DEFAULT_THROTTLE_RATES": rates,
        },
        CACHES={
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": "trustgrid-rate-limit-tests",
            }
        },
    ):
        cache.clear()
        yield
        cache.clear()


@pytest.mark.django_db
def test_worker_lease_limit_returns_429(tg_worker_client):
    with isolated_throttles({"worker_lease": "1/min"}):
        first = tg_worker_client.post("/api/worker/tasks/lease/")
        second = tg_worker_client.post("/api/worker/tasks/lease/")

    assert first.status_code == 204
    assert second.status_code == 429


@pytest.mark.django_db
def test_worker_rate_limits_are_independent(tg_owner, tg_worker):
    _, first_key = tg_worker
    second_worker, second_key = create_worker(
        tg_owner,
        "Independent Rate Limit Worker",
    )

    first_client = APIClient()
    first_client.credentials(HTTP_AUTHORIZATION=f"Bearer {first_key}")

    second_client = APIClient()
    second_client.credentials(HTTP_AUTHORIZATION=f"Bearer {second_key}")

    assert second_worker.status == Worker.Status.ACTIVE

    with isolated_throttles({"worker_lease": "1/min"}):
        first_request = first_client.post("/api/worker/tasks/lease/")
        second_request = second_client.post("/api/worker/tasks/lease/")
        first_repeat = first_client.post("/api/worker/tasks/lease/")

    assert first_request.status_code == 204
    assert second_request.status_code == 204
    assert first_repeat.status_code == 429


@pytest.mark.django_db
def test_admin_registration_limit_returns_429(tg_admin_client, tg_owner):
    payload = {
        "owner_id": tg_owner.pk,
        "name": "Rate Limited Worker",
    }

    with isolated_throttles({"admin_register": "1/min"}):
        first = tg_admin_client.post(
            "/api/admin/workers/",
            payload,
            format="json",
        )
        second = tg_admin_client.post(
            "/api/admin/workers/",
            payload,
            format="json",
        )

    assert first.status_code == 201
    assert second.status_code == 429
    assert Worker.objects.filter(name="Rate Limited Worker").count() == 1


@pytest.mark.django_db
def test_admin_rate_limits_are_independent(tg_owner, tg_admin):
    User = get_user_model()
    second_admin = User.objects.create_user(
        username="second-rate-limit-admin",
        password="test-password",
        is_staff=True,
    )

    first_client = APIClient()
    first_client.force_authenticate(user=tg_admin)

    second_client = APIClient()
    second_client.force_authenticate(user=second_admin)

    payload = {
        "owner_id": tg_owner.pk,
        "name": "Independent Admin Worker",
    }

    with isolated_throttles({"admin_register": "1/min"}):
        first_request = first_client.post(
            "/api/admin/workers/",
            payload,
            format="json",
        )
        second_request = second_client.post(
            "/api/admin/workers/",
            payload,
            format="json",
        )
        first_repeat = first_client.post(
            "/api/admin/workers/",
            payload,
            format="json",
        )

    assert first_request.status_code == 201
    assert second_request.status_code == 201
    assert first_repeat.status_code == 429
    assert Worker.objects.filter(name="Independent Admin Worker").count() == 2


@pytest.mark.django_db
def test_fraud_read_and_review_have_separate_limits(
    tg_admin_client,
    tg_admin,
    tg_worker,
):
    worker, _ = tg_worker

    assessment = save_worker_risk_assessment(
        worker=worker,
        baseline={
            "risk_score": 35,
            "risk_level": "MEDIUM",
            "confidence": 0.75,
            "reasons": ["Rate limit test."],
        },
        features={"execution_count": 20},
        sample_size=20,
        model_version="rate-limit-test",
    )

    with isolated_throttles(
        {
            "fraud_read": "1/min",
            "fraud_review": "1/min",
        }
    ):
        first_read = tg_admin_client.get("/api/admin/fraud/assessments/")
        second_read = tg_admin_client.get("/api/admin/fraud/assessments/")

        first_review = tg_admin_client.post(
            f"/api/admin/fraud/assessments/{assessment.pk}/reviews/",
            {
                "decision": "CONFIRMED",
                "notes": "Rate limit test.",
            },
            format="json",
        )
        second_review = tg_admin_client.post(
            f"/api/admin/fraud/assessments/{assessment.pk}/reviews/",
            {
                "decision": "DISMISSED",
                "notes": "Second review should be throttled.",
            },
            format="json",
        )

    assert first_read.status_code == 200
    assert second_read.status_code == 429
    assert first_review.status_code == 201
    assert second_review.status_code == 429

    assert WorkerRiskReview.objects.filter(assessment=assessment).count() == 1


@pytest.mark.django_db
def test_worker_heartbeat_limit_returns_429(tg_worker_client):
    with isolated_throttles({"worker_heartbeat": "1/min"}):
        first = tg_worker_client.post("/api/worker/heartbeat/")
        second = tg_worker_client.post("/api/worker/heartbeat/")

    assert first.status_code == 200
    assert second.status_code == 429


@pytest.mark.django_db
def test_worker_submit_limit_returns_429(tg_worker_client, tg_owner):
    from jobs.models import Job, Task

    job = Job.objects.create(
        owner=tg_owner,
        name="Rate Limited Submission Job",
        task_count=1,
    )
    task = Task.objects.create(
        job=job,
        sequence=0,
        input_payload={"operation": "add", "values": [10, 20]},
    )

    lease = tg_worker_client.post("/api/worker/tasks/lease/")
    assert lease.status_code == 200

    url = f"/api/worker/tasks/{lease.data['instance_id']}/submit/"
    payload = {
        "nonce": lease.data["nonce"],
        "result": {"value": 30},
    }

    with isolated_throttles({"worker_submit": "1/min"}):
        first = tg_worker_client.post(url, payload, format="json")
        second = tg_worker_client.post(url, payload, format="json")

    assert first.status_code == 200
    assert second.status_code == 429
    task.refresh_from_db()
    assert task.status == Task.Status.COMPLETE


@pytest.mark.django_db
def test_admin_job_creation_limit_returns_429(tg_admin_client, tg_owner):
    payload = {
        "owner_id": tg_owner.pk,
        "name": "Rate Limited Job",
        "tasks": [{"number": 1}],
    }

    with isolated_throttles({"admin_job_create": "1/min"}):
        first = tg_admin_client.post(
            "/api/jobs/",
            payload,
            format="json",
        )
        second = tg_admin_client.post(
            "/api/jobs/",
            payload,
            format="json",
        )

    assert first.status_code == 201
    assert second.status_code == 429

    from jobs.models import Job

    assert Job.objects.filter(name="Rate Limited Job").count() == 1
