
import pytest
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from coordinator.accounts.authentication import WorkerAuthentication
from coordinator.accounts.models import Owner, Worker
from coordinator.accounts.security import (
    extract_key_prefix,
    generate_api_key,
    hash_api_key,
)
from coordinator.accounts.services import create_worker


@pytest.fixture
def owner(db):
    return Owner.objects.create(
        name="Test Organization",
        slug="test-organization",
    )


@pytest.fixture
def worker_and_key(owner):
    return create_worker(owner, "Test Worker")


def test_api_key_generation():
    raw_key, prefix, key_hash = generate_api_key()

    assert raw_key.startswith(f"tg_live_{prefix}.")
    assert len(prefix) == 12
    assert len(key_hash) == 64
    assert key_hash == hash_api_key(raw_key)
    assert extract_key_prefix(raw_key) == prefix


def test_invalid_api_key_format():
    assert extract_key_prefix("invalid-key") is None
    assert extract_key_prefix("tg_wrong_prefix.secret") is None
    assert extract_key_prefix("tg_live_invalid.secret") is None


@pytest.mark.django_db
def test_worker_creation_stores_only_hash(owner):
    worker, raw_key = create_worker(owner, "Worker One")

    worker.refresh_from_db()

    assert worker.name == "Worker One"
    assert worker.owner == owner
    assert worker.status == Worker.Status.ACTIVE
    assert worker.api_key_prefix in raw_key
    assert worker.api_key_hash == hash_api_key(raw_key)
    assert worker.api_key_hash != raw_key


@pytest.mark.django_db
def test_valid_worker_authentication(worker_and_key):
    worker, raw_key = worker_and_key
    request = APIRequestFactory().get(
        "/",
        HTTP_AUTHORIZATION=f"Bearer {raw_key}",
    )

    result = WorkerAuthentication().authenticate(request)

    assert result is not None
    authenticated_worker, auth = result
    assert authenticated_worker.pk == worker.pk
    assert auth is None


@pytest.mark.django_db
def test_invalid_worker_key_is_rejected(worker_and_key):
    _, raw_key = worker_and_key
    invalid_key = raw_key + "wrong"

    request = APIRequestFactory().get(
        "/",
        HTTP_AUTHORIZATION=f"Bearer {invalid_key}",
    )

    with pytest.raises(AuthenticationFailed):
        WorkerAuthentication().authenticate(request)


@pytest.mark.django_db
def test_suspended_worker_cannot_authenticate(worker_and_key):
    worker, raw_key = worker_and_key
    worker.status = Worker.Status.SUSPENDED
    worker.save(update_fields=["status"])

    request = APIRequestFactory().get(
        "/",
        HTTP_AUTHORIZATION=f"Bearer {raw_key}",
    )

    with pytest.raises(AuthenticationFailed):
        WorkerAuthentication().authenticate(request)


@pytest.mark.django_db
def test_inactive_owner_worker_cannot_authenticate(worker_and_key):
    worker, raw_key = worker_and_key
    worker.owner.is_active = False
    worker.owner.save(update_fields=["is_active"])

    request = APIRequestFactory().get(
        "/",
        HTTP_AUTHORIZATION=f"Bearer {raw_key}",
    )

    with pytest.raises(AuthenticationFailed):
        WorkerAuthentication().authenticate(request)


@pytest.mark.django_db
def test_missing_authorization_returns_none():
    request = APIRequestFactory().get("/")

    result = WorkerAuthentication().authenticate(request)

    assert result is None
