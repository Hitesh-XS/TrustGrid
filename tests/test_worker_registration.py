import pytest
from accounts.models import Owner, Worker
from accounts.security import hash_api_key
from accounts.services import create_worker
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient


@pytest.fixture
def owner(db):
    return Owner.objects.create(
        name="Registration Test Organization",
        slug="registration-test-organization",
    )


@pytest.fixture
def staff_user(db):
    User = get_user_model()
    return User.objects.create_user(
        username="trustgrid-admin",
        password="test-password",
        is_staff=True,
    )


@pytest.fixture
def normal_user(db):
    User = get_user_model()
    return User.objects.create_user(
        username="regular-user",
        password="test-password",
        is_staff=False,
    )


@pytest.fixture
def admin_client(staff_user):
    client = APIClient()
    client.force_authenticate(user=staff_user)
    return client


@pytest.fixture
def regular_client(normal_user):
    client = APIClient()
    client.force_authenticate(user=normal_user)
    return client


ENDPOINT = "/api/admin/workers/"


@pytest.mark.django_db
def test_staff_can_register_worker(admin_client, owner):
    response = admin_client.post(
        ENDPOINT,
        {
            "owner_id": owner.id,
            "name": "Worker Alpha",
        },
        format="json",
    )

    assert response.status_code == 201
    assert response.data["name"] == "Worker Alpha"
    assert response.data["owner_id"] == owner.id
    assert response.data["status"] == Worker.Status.ACTIVE
    assert response.data["api_key"].startswith("tg_live_")

    worker = Worker.objects.get(id=response.data["id"])

    assert worker.owner == owner
    assert worker.api_key_hash == hash_api_key(response.data["api_key"])
    assert worker.api_key_hash != response.data["api_key"]


@pytest.mark.django_db
def test_registration_requires_authentication(owner):
    client = APIClient()

    response = client.post(
        ENDPOINT,
        {
            "owner_id": owner.id,
            "name": "Unauthorized Worker",
        },
        format="json",
    )

    assert response.status_code in (401, 403)
    assert Worker.objects.count() == 0


@pytest.mark.django_db
def test_regular_user_cannot_register_worker(regular_client, owner):
    response = regular_client.post(
        ENDPOINT,
        {
            "owner_id": owner.id,
            "name": "Unauthorized Worker",
        },
        format="json",
    )

    assert response.status_code == 403
    assert Worker.objects.count() == 0


@pytest.mark.django_db
def test_registration_rejects_nonexistent_owner(admin_client):
    response = admin_client.post(
        ENDPOINT,
        {
            "owner_id": 999999,
            "name": "Worker Beta",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Worker.objects.count() == 0


@pytest.mark.django_db
def test_registration_rejects_inactive_owner(admin_client, owner):
    owner.is_active = False
    owner.save(update_fields=["is_active"])

    response = admin_client.post(
        ENDPOINT,
        {
            "owner_id": owner.id,
            "name": "Worker Gamma",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Worker.objects.count() == 0


@pytest.mark.django_db
def test_registration_rejects_blank_worker_name(admin_client, owner):
    response = admin_client.post(
        ENDPOINT,
        {
            "owner_id": owner.id,
            "name": "   ",
        },
        format="json",
    )

    assert response.status_code == 400
    assert Worker.objects.count() == 0


@pytest.mark.django_db
def test_registration_requires_owner_id(admin_client):
    response = admin_client.post(
        ENDPOINT,
        {"name": "Worker Delta"},
        format="json",
    )

    assert response.status_code == 400
    assert Worker.objects.count() == 0


@pytest.mark.django_db
def test_create_worker_rejects_inactive_owner(owner):
    owner.is_active = False
    owner.save(update_fields=["is_active"])

    with pytest.raises(ValidationError, match="inactive"):
        create_worker(owner=owner, name="Inactive Owner Worker")

    assert Worker.objects.count() == 0


@pytest.mark.django_db
def test_create_worker_rejects_unsaved_owner():
    unsaved_owner = Owner(
        name="Unsaved Organization",
        slug="unsaved-organization",
    )

    with pytest.raises(ValidationError, match="saved"):
        create_worker(owner=unsaved_owner, name="Unsaved Owner Worker")

    assert Worker.objects.count() == 0
