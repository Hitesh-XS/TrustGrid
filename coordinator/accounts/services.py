
from .models import Owner, Worker
from .security import generate_api_key


def create_worker(owner: Owner, name: str) -> tuple[Worker, str]:
    """
    Create a worker and issue its API key.

    Returns the worker and raw API key. The raw key must be
    delivered securely to the worker and must not be logged.
    """
    raw_key, key_prefix, key_hash = generate_api_key()

    worker = Worker.objects.create(
        owner=owner,
        name=name,
        api_key_prefix=key_prefix,
        api_key_hash=key_hash,
    )

    return worker, raw_key
