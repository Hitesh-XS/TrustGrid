
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class WorkerRiskAssessment(models.Model):
    """Immutable historical snapshot of a worker's fraud risk assessment."""

    class RiskLevel(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        CRITICAL = "CRITICAL", "Critical"

    worker = models.ForeignKey(
        "accounts.Worker",
        on_delete=models.PROTECT,
        related_name="risk_assessments",
    )

    risk_score = models.PositiveSmallIntegerField(
        validators=[
            MinValueValidator(0),
            MaxValueValidator(100),
        ],
    )

    risk_level = models.CharField(
        max_length=10,
        choices=RiskLevel.choices,
    )

    anomaly_score = models.FloatField(
        null=True,
        blank=True,
    )

    is_anomaly = models.BooleanField(
        null=True,
        blank=True,
    )

    features = models.JSONField(default=dict)
    reasons = models.JSONField(default=list)

    sample_size = models.PositiveIntegerField(default=0)

    confidence = models.FloatField(
        validators=[
            MinValueValidator(0.0),
            MaxValueValidator(1.0),
        ],
    )

    model_version = models.CharField(max_length=100)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["worker", "-created_at"]),
            models.Index(fields=["risk_level", "-created_at"]),
        ]

    def __str__(self):
        return (
            f"Worker {self.worker_id}: "
            f"{self.risk_level} risk ({self.risk_score})"
        )
