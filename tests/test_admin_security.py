import pytest
from accounts.models import Owner, Worker
from django.contrib import admin
from django.urls import reverse


@pytest.fixture
def django_admin_client(client, tg_admin):
    client.force_login(tg_admin)
    return client


@pytest.mark.django_db
def test_worker_admin_displays_prefix_but_not_hash(
    django_admin_client,
    tg_worker,
):
    worker, _ = tg_worker

    url = reverse(
        "admin:accounts_worker_change",
        args=[worker.pk],
    )
    response = django_admin_client.get(url)

    assert response.status_code == 200
    assert worker.api_key_prefix in response.content.decode()
    assert worker.api_key_hash not in response.content.decode()


@pytest.mark.django_db
def test_worker_admin_rejects_manual_creation(
    django_admin_client,
):
    url = reverse("admin:accounts_worker_add")

    response = django_admin_client.get(url)

    assert response.status_code == 403


@pytest.mark.django_db
def test_worker_admin_disables_deletion(
    django_admin_client,
    tg_worker,
):
    worker, _ = tg_worker

    url = reverse(
        "admin:accounts_worker_delete",
        args=[worker.pk],
    )
    response = django_admin_client.get(url)

    assert response.status_code == 403

    assert Worker.objects.filter(pk=worker.pk).exists()


@pytest.mark.django_db
def test_worker_admin_prefix_is_read_only(
    tg_admin,
):
    worker_admin = admin.site._registry[Worker]

    assert "api_key_prefix" in worker_admin.get_readonly_fields(
        request=None,
        obj=None,
    )
    assert "api_key_hash" in worker_admin.exclude


@pytest.mark.django_db
def test_owner_admin_disables_deletion(
    django_admin_client,
    tg_owner,
):
    url = reverse(
        "admin:accounts_owner_delete",
        args=[tg_owner.pk],
    )
    response = django_admin_client.get(url)

    assert response.status_code == 403
    assert Owner.objects.filter(pk=tg_owner.pk).exists()
