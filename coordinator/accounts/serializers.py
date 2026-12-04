
from rest_framework import serializers

from .models import Owner


class WorkerRegistrationSerializer(serializers.Serializer):
    owner_id = serializers.IntegerField()
    name = serializers.CharField(max_length=150, trim_whitespace=True)

    def validate_owner_id(self, value):
        owner_exists = Owner.objects.filter(
            pk=value,
            is_active=True,
        ).exists()

        if not owner_exists:
            raise serializers.ValidationError(
                "The specified owner does not exist or is inactive."
            )

        return value

    def validate_name(self, value):
        if not value:
            raise serializers.ValidationError(
                "Worker name cannot be empty."
            )

        return value
