
from rest_framework import serializers

from .models import Owner


class WorkerRegistrationSerializer(serializers.Serializer):
    owner_id = serializers.PrimaryKeyRelatedField(
        queryset=Owner.objects.filter(is_active=True),
        source="owner",
    )
    name = serializers.CharField(
        max_length=150,
        trim_whitespace=True,
    )

    def validate_name(self, value):
        if not value:
            raise serializers.ValidationError("Worker name cannot be empty.")

        return value
