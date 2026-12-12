
from rest_framework import serializers

from fraud.models import WorkerRiskAssessment, WorkerRiskReview


class WorkerRiskReviewSerializer(serializers.ModelSerializer):
    reviewer_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = WorkerRiskReview
        fields = [
            "id",
            "reviewer_id",
            "decision",
            "notes",
            "created_at",
        ]
        read_only_fields = fields


class WorkerRiskReviewCreateSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(
        choices=WorkerRiskReview.Decision.choices,
    )
    notes = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
    )


class WorkerRiskAssessmentListSerializer(serializers.ModelSerializer):
    worker_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = WorkerRiskAssessment
        fields = [
            "id",
            "worker_id",
            "risk_score",
            "risk_level",
            "anomaly_score",
            "is_anomaly",
            "sample_size",
            "confidence",
            "model_version",
            "created_at",
        ]
        read_only_fields = fields


class WorkerRiskAssessmentDetailSerializer(serializers.ModelSerializer):
    worker_id = serializers.IntegerField(read_only=True)
    reviews = WorkerRiskReviewSerializer(many=True, read_only=True)

    class Meta:
        model = WorkerRiskAssessment
        fields = [
            "id",
            "worker_id",
            "risk_score",
            "risk_level",
            "anomaly_score",
            "is_anomaly",
            "features",
            "reasons",
            "sample_size",
            "confidence",
            "model_version",
            "created_at",
            "reviews",
        ]
        read_only_fields = fields
