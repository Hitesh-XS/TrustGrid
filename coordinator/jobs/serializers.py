from django.conf import settings
from rest_framework import serializers

from accounts.models import Owner

from .models import Job


class JobCreateSerializer(serializers.Serializer):
    owner_id = serializers.PrimaryKeyRelatedField(
        queryset=Owner.objects.filter(is_active=True),
        source="owner",
    )
    name = serializers.CharField(max_length=150, trim_whitespace=True)
    metadata = serializers.JSONField(required=False, default=dict)
    replication_factor = serializers.IntegerField(
        min_value=1,
        required=False,
        default=1,
    )
    tasks = serializers.ListField(
        child=serializers.JSONField(),
        min_length=1,
        max_length=1000,
    )

    def validate_name(self, value):
        if not value:
            raise serializers.ValidationError("Job name cannot be empty.")
        return value

    def validate_metadata(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Metadata must be a JSON object.")
        return value

    def validate_tasks(self, value):
        for index, payload in enumerate(value):
            if not isinstance(payload, dict):
                raise serializers.ValidationError(
                    f"Task {index} input must be a JSON object."
                )
        return value

    def validate_replication_factor(self, value):
        max_attempts = settings.TRUSTGRID_MAX_TASK_ATTEMPTS

        if value > max_attempts:
            raise serializers.ValidationError(
                "Replication factor cannot exceed the maximum task attempts "
                f"({max_attempts})."
            )

        return value

    def validate(self, attrs):
        if not isinstance(attrs.get("metadata", {}), dict):
            raise serializers.ValidationError(
                {"metadata": "Metadata must be a JSON object."}
            )
        return attrs


class JobDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = Job
        fields = (
            "id",
            "owner_id",
            "name",
            "status",
            "metadata",
            "task_count",
            "replication_factor",
            "created_at",
        )
        read_only_fields = fields