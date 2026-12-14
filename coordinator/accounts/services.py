from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Owner, Worker
from .security import generate_api_key


@transaction.atomic
def create_worker(owner: Owner, name: str) -> tuple[Worker, str]:
    """
    Create a worker and issue its API key.

    Returns the worker and raw API key. The raw key must be
    delivered securely to the worker and must not be logged.
    """
    if owner.pk is None:
        raise ValidationError("Owner must be saved before worker registration.")

    locked_owner = (
        Owner.objects.select_for_update()
        .filter(
            pk=owner.pk,
            is_active=True,
        )
        .first()
    )

    if locked_owner is None:
        raise ValidationError("Owner does not exist or is inactive.")

    if not isinstance(name, str) or not name.strip():
        raise ValidationError("Worker name cannot be empty.")

    raw_key, key_prefix, key_hash = generate_api_key()

    worker = Worker.objects.create(
        owner=locked_owner,
        name=name.strip(),
        api_key_prefix=key_prefix,
        api_key_hash=key_hash,
    )

    return worker, raw_key
