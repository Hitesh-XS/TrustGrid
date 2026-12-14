
from rest_framework import status
from rest_framework.authentication import BasicAuthentication, SessionAuthentication
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import JobCreateSerializer, JobDetailSerializer
from .services import create_job


class JobCreateView(APIView):
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAdminUser]
    throttle_scope = "admin_job_create"

    def post(self, request):
        serializer = JobCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        job = create_job(
            owner=data["owner"],
            name=data["name"],
            metadata=data["metadata"],
            task_payloads=data["tasks"],
            replication_factor=data["replication_factor"],
        )

        return Response(
            JobDetailSerializer(job).data,
            status=status.HTTP_201_CREATED,
        )
