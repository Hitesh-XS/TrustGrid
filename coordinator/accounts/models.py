from django.db import models


class Owner(models.Model):
    """An organization or individual that owns workers and submits jobs."""

    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Worker(models.Model):
    """A registered machine or process that executes TrustGrid tasks."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        OFFLINE = "offline", "Offline"
        SUSPENDED = "suspended", "Suspended"
        REVOKED = "revoked", "Revoked"

    owner = models.ForeignKey(
        Owner,
        on_delete=models.CASCADE,
        related_name="workers",
    )
    name = models.CharField(max_length=150)
    platform_class = models.CharField(
        max_length=50,
        default="cpu",
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )

    # Only the key prefix and hash are persisted. Never store the raw key.
    api_key_prefix = models.CharField(max_length=12, unique=True)
    api_key_hash = models.CharField(max_length=64)

    last_seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.owner.name})"
