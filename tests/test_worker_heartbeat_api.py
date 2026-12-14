import pytest
from accounts.models import Worker
from rest_framework.test import APIClient

HEARTBEAT_URL = "/api/worker/heartbeat/"


@pytest.mark.django_db
def test_anonymous_worker_cannot_send_heartbeat():
    response = APIClient().post(HEARTBEAT_URL)

    assert response.status_code == 401


@pytest.mark.django_db
@pytest.mark.parametrize(
    "authorization",
    [
        "Bearer invalid-key",
        "Basic invalid-key",
        "Bearer",
        "Bearer malformed",
    ],
)
def test_invalid_worker_credentials_cannot_send_heartbeat(authorization):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=authorization)

    response = client.post(HEARTBEAT_URL)

    assert response.status_code == 401


@pytest.mark.django_db
def test_active_worker_can_send_heartbeat(tg_worker, tg_worker_client):
    worker, _ = tg_worker

    response = tg_worker_client.post(HEARTBEAT_URL)

    assert response.status_code == 200
    assert response.data["status"] == "ok"

    worker.refresh_from_db()
    assert worker.status == Worker.Status.ACTIVE
    assert worker.last_seen_at is not None


@pytest.mark.django_db
def test_offline_worker_can_reconnect_through_heartbeat(
    tg_worker,
    tg_worker_client,
):
    worker, _ = tg_worker
    worker.status = Worker.Status.OFFLINE
    worker.save(update_fields=["status"])

    response = tg_worker_client.post(HEARTBEAT_URL)

    assert response.status_code == 200

    worker.refresh_from_db()
    assert worker.status == Worker.Status.ACTIVE
    assert worker.last_seen_at is not None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "worker_status",
    [Worker.Status.SUSPENDED, Worker.Status.REVOKED],
)
def test_ineligible_worker_cannot_send_heartbeat(
    tg_worker,
    tg_worker_client,
    worker_status,
):
    worker, _ = tg_worker
    worker.status = worker_status
    worker.save(update_fields=["status"])

    response = tg_worker_client.post(HEARTBEAT_URL)

    assert response.status_code == 401


@pytest.mark.django_db
def test_worker_with_inactive_owner_cannot_send_heartbeat(
    tg_owner,
    tg_worker,
):
    worker, raw_key = tg_worker
    tg_owner.is_active = False
    tg_owner.save(update_fields=["is_active"])

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw_key}")

    response = client.post(HEARTBEAT_URL)

    assert response.status_code == 401

    worker.refresh_from_db()
    assert worker.status == Worker.Status.ACTIVE
