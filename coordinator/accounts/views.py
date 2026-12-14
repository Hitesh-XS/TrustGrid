
from rest_framework import status
from rest_framework.authentication import BasicAuthentication, SessionAuthentication
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import WorkerRegistrationSerializer
from .services import create_worker


class WorkerRegistrationView(APIView):
    """
    Register a worker.

    Only authenticated Django staff users may register workers.
    """

    authentication_classes = [
        SessionAuthentication,
        BasicAuthentication,
    ]
    permission_classes = [IsAdminUser]
    throttle_scope = "admin_register"

    def post(self, request):
        serializer = WorkerRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        owner = serializer.validated_data["owner"]
        name = serializer.validated_data["name"]

        worker, raw_key = create_worker(owner=owner, name=name)

        return Response(
            {
                "id": worker.id,
                "name": worker.name,
                "owner_id": worker.owner_id,
                "status": worker.status,
                "api_key": raw_key,
                "message": (
                    "Worker registered successfully. "
                    "Store the API key securely; it will not be shown again."
                ),
            },
            status=status.HTTP_201_CREATED,
        )
