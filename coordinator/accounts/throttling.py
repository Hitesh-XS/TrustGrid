from django.core.exceptions import ImproperlyConfigured
from rest_framework.settings import api_settings
from rest_framework.throttling import ScopedRateThrottle

from accounts.models import Worker


class TrustGridScopedRateThrottle(ScopedRateThrottle):
    """
    Apply scoped limits using authenticated identity where available.

    Workers are identified by worker ID.
    Django users are identified by user ID.
    Anonymous requests fall back to their client IP address.
    """

    def get_rate(self):
        if not self.scope:
            return None

        try:
            return api_settings.DEFAULT_THROTTLE_RATES[self.scope]
        except KeyError as exc:
            raise ImproperlyConfigured(
                f"No default throttle rate set for '{self.scope}' scope."
            ) from exc

    def get_cache_key(self, request, view):
        user = request.user

        if isinstance(user, Worker):
            identity = f"worker:{user.pk}"
        elif getattr(user, "is_authenticated", False):
            identity = f"user:{user.pk}"
        else:
            identity = self.get_ident(request)

        return self.cache_format % {
            "scope": self.scope,
            "ident": identity,
        }
