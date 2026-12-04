
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Owner
from .serializers import WorkerRegistrationSerializer
from .services import create_worker


class WorkerRegistrationView(APIView):
    """
    Register a worker.

    Only authenticated Django staff users can register workers.
    The raw API key is returned once and is never stored.
    """

    permission_classes = [IsAdminUser]

    def post(self, request):
        serializer = WorkerRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        owner = get_object_or_404(
            Owner,
            pk=serializer.validated_data["owner_id"],
            is_active=True,
        )

        worker, raw_key = create_worker(
            owner=owner,
            name=serializer.validated_data["name"],
        )

        return Response(
            {
                "id": worker.id,
                "name": worker.name,
                "owner_id": owner.id,
                "status": worker.status,
                "api_key": raw_key,
                "message": (
                    "Worker registered successfully. "
                    "Store this API key securely; it will not be shown again."
                ),
            },
            status=status.HTTP_201_CREATED,
        )
