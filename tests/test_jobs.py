import pytest
from accounts.models import Owner
from django.core.exceptions import ValidationError
from jobs.models import Job, Task
from jobs.services import create_job


@pytest.mark.django_db
def test_admin_creates_job_and_shards_tasks(tg_admin_client, tg_owner):
    response = tg_admin_client.post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Image Processing",
            "metadata": {"source": "test"},
            "tasks": [
                {"image_id": "image-001"},
                {"image_id": "image-002"},
                {"image_id": "image-003"},
            ],
        },
        format="json",
    )

    assert response.status_code == 201

    job = Job.objects.get(pk=response.data["id"])
    tasks = list(job.tasks.all())

    assert job.owner == tg_owner
    assert job.task_count == 3
    assert job.replication_factor == 1
    assert job.status == Job.Status.PENDING

    assert [task.sequence for task in tasks] == [0, 1, 2]

    assert tasks[0].input_payload == {"image_id": "image-001"}
    assert tasks[1].input_payload == {"image_id": "image-002"}
    assert tasks[2].input_payload == {"image_id": "image-003"}

    assert all(task.status == Task.Status.PENDING for task in tasks)


@pytest.mark.django_db
def test_job_creation_requires_admin(tg_owner):
    from rest_framework.test import APIClient

    response = APIClient().post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Unauthorized Job",
            "tasks": [{"number": 1}],
        },
        format="json",
    )

    assert response.status_code in (401, 403)
    assert Job.objects.count() == 0


@pytest.mark.django_db
def test_job_rejects_empty_task_list(tg_admin_client, tg_owner):
    response = tg_admin_client.post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Empty Job",
            "tasks": [],
        },
        format="json",
    )

    assert response.status_code == 400
    assert Job.objects.count() == 0


@pytest.mark.django_db
def test_job_rejects_non_object_task_input(tg_admin_client, tg_owner):
    response = tg_admin_client.post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Invalid Job",
            "tasks": ["not-an-object"],
        },
        format="json",
    )

    assert response.status_code == 400
    assert Job.objects.count() == 0


@pytest.mark.django_db
def test_job_rejects_inactive_owner(tg_admin_client, tg_owner):
    tg_owner.is_active = False
    tg_owner.save(update_fields=["is_active"])

    response = tg_admin_client.post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Inactive Owner Job",
            "tasks": [{"number": 1}],
        },
        format="json",
    )

    assert response.status_code == 400
    assert Job.objects.count() == 0


@pytest.mark.django_db
def test_job_rejects_replication_factor_above_max_attempts(
    tg_admin_client,
    tg_owner,
):
    from django.conf import settings

    response = tg_admin_client.post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Excessive Replication Job",
            "replication_factor": settings.TRUSTGRID_MAX_TASK_ATTEMPTS + 1,
            "tasks": [{"number": 1}],
        },
        format="json",
    )

    assert response.status_code == 400
    assert Job.objects.count() == 0


@pytest.mark.django_db
def test_job_creation_saves_custom_replication_factor(
    tg_admin_client,
    tg_owner,
):
    response = tg_admin_client.post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Replicated Job",
            "replication_factor": 3,
            "tasks": [{"number": 1}],
        },
        format="json",
    )

    assert response.status_code == 201

    job = Job.objects.get(pk=response.data["id"])

    assert job.replication_factor == 3


@pytest.mark.django_db
def test_create_job_rejects_unsaved_owner():
    owner = Owner(name="Unsaved Owner", slug="unsaved-owner")

    with pytest.raises(ValidationError, match="saved owner"):
        create_job(
            owner=owner,
            name="Test Job",
            metadata={},
            task_payloads=[{"number": 1}],
        )

    assert Job.objects.count() == 0
    assert Task.objects.count() == 0


@pytest.mark.django_db
def test_create_job_rejects_inactive_owner(tg_owner):
    tg_owner.is_active = False
    tg_owner.save(update_fields=["is_active"])

    with pytest.raises(ValidationError, match="inactive"):
        create_job(
            owner=tg_owner,
            name="Test Job",
            metadata={},
            task_payloads=[{"number": 1}],
        )

    assert Job.objects.count() == 0
    assert Task.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name",
    ["", "   ", "x" * 151],
)
def test_create_job_rejects_invalid_name(tg_owner, name):
    with pytest.raises(ValidationError):
        create_job(
            owner=tg_owner,
            name=name,
            metadata={},
            task_payloads=[{"number": 1}],
        )

    assert Job.objects.count() == 0
    assert Task.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize("metadata", [None, [], "invalid", 123])
def test_create_job_rejects_non_object_metadata(tg_owner, metadata):
    with pytest.raises(ValidationError, match="Metadata"):
        create_job(
            owner=tg_owner,
            name="Test Job",
            metadata=metadata,
            task_payloads=[{"number": 1}],
        )

    assert Job.objects.count() == 0
    assert Task.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "task_payloads",
    [
        [],
        [{"number": 1}, "invalid"],
        "invalid",
        None,
    ],
)
def test_create_job_rejects_invalid_task_payloads(tg_owner, task_payloads):
    with pytest.raises(ValidationError):
        create_job(
            owner=tg_owner,
            name="Test Job",
            metadata={},
            task_payloads=task_payloads,
        )

    assert Job.objects.count() == 0
    assert Task.objects.count() == 0


@pytest.mark.django_db
def test_create_job_rejects_more_than_1000_tasks(tg_owner):
    with pytest.raises(ValidationError, match="1000"):
        create_job(
            owner=tg_owner,
            name="Oversized Job",
            metadata={},
            task_payloads=[{"number": index} for index in range(1001)],
        )

    assert Job.objects.count() == 0
    assert Task.objects.count() == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "replication_factor",
    [0, -1, 6, True, 1.5, "2"],
)
def test_create_job_rejects_invalid_replication_factor(
    tg_owner,
    replication_factor,
):
    with pytest.raises(ValidationError, match="Replication factor"):
        create_job(
            owner=tg_owner,
            name="Invalid Replication Job",
            metadata={},
            task_payloads=[{"number": 1}],
            replication_factor=replication_factor,
        )

    assert Job.objects.count() == 0
    assert Task.objects.count() == 0


@pytest.mark.django_db
def test_regular_user_cannot_create_job(tg_owner):
    from django.contrib.auth import get_user_model
    from rest_framework.test import APIClient

    user = get_user_model().objects.create_user(
        username="regular-job-user",
        password="test-password",
        is_staff=False,
    )
    client = APIClient()
    client.force_authenticate(user=user)

    response = client.post(
        "/api/jobs/",
        {
            "owner_id": tg_owner.id,
            "name": "Unauthorized Job",
            "tasks": [{"number": 1}],
        },
        format="json",
    )

    assert response.status_code == 403
    assert Job.objects.count() == 0
    assert Task.objects.count() == 0
