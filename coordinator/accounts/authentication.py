
import hmac

from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .models import Worker
from .security import extract_key_prefix, hash_api_key


class WorkerAuthentication(BaseAuthentication):
    """
    Authenticate workers using:

        Authorization: Bearer <worker-api-key>
    """

    def authenticate(self, request):
        authorization = request.META.get("HTTP_AUTHORIZATION", "")

        if not authorization:
            return None

        parts = authorization.split(None, 1)

        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise AuthenticationFailed("Invalid authorization header.")

        raw_key = parts[1].strip()
        key_prefix = extract_key_prefix(raw_key)

        if key_prefix is None:
            raise AuthenticationFailed("Invalid worker API key.")

        worker = (
            Worker.objects.select_related("owner")
            .filter(
                api_key_prefix=key_prefix,
                status=Worker.Status.ACTIVE,
                owner__is_active=True,
            )
            .first()
        )

        if worker is None:
            raise AuthenticationFailed("Invalid or inactive worker.")

        supplied_hash = hash_api_key(raw_key)

        if not hmac.compare_digest(worker.api_key_hash, supplied_hash):
            raise AuthenticationFailed("Invalid worker API key.")

        return worker, None

    def authenticate_header(self, request):
        return "Bearer"
