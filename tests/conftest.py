
import pytest
from rest_framework.test import APIClient

from accounts.models import Owner
from accounts.services import create_worker


@pytest.fixture
def tg_owner(db):
    return Owner.objects.create(
        name="TrustGrid Test Owner",
        slug="trustgrid-test-owner",
    )


@pytest.fixture
def tg_worker(tg_owner):
    return create_worker(tg_owner, "Test Worker")


@pytest.fixture
def tg_admin(db):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.create_superuser(
        username="tg-test-admin",
        email="tg-admin@example.com",
        password="test-password-123",
    )


@pytest.fixture
def tg_admin_client(tg_admin):
    client = APIClient()
    client.force_authenticate(user=tg_admin)
    return client


@pytest.fixture
def tg_worker_client(tg_worker):
    _, raw_key = tg_worker
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw_key}")
    return client
