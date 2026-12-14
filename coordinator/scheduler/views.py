from accounts.authentication import (
    WorkerAuthentication,
    WorkerHeartbeatAuthentication,
)
from accounts.models import Worker
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView

from .services import lease_next_task, submit_task_result


class IsWorkerAuthenticated(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.user, Worker)


class ResultSubmissionSerializer(serializers.Serializer):
    nonce = serializers.CharField()
    result = serializers.JSONField()

    def validate_result(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Result must be a JSON object.")
        return value


class WorkerLeaseView(APIView):
    authentication_classes = [WorkerAuthentication]
    permission_classes = [IsWorkerAuthenticated]
    throttle_scope = "worker_lease"

    def post(self, request):
        leased = lease_next_task(request.user)

        if leased is None:
            return Response(
                {"detail": "No task currently available."},
                status=status.HTTP_204_NO_CONTENT,
            )

        instance, nonce = leased

        return Response(
            {
                "instance_id": instance.id,
                "task_id": instance.task_id,
                "job_id": instance.task.job_id,
                "sequence": instance.task.sequence,
                "input": instance.task.input_payload,
                "nonce": nonce,
                "lease_expires_at": instance.lease_expires_at,
            },
            status=status.HTTP_200_OK,
        )


class WorkerResultView(APIView):
    authentication_classes = [WorkerAuthentication]
    permission_classes = [IsWorkerAuthenticated]
    throttle_scope = "worker_submit"

    def post(self, request, instance_id):
        serializer = ResultSubmissionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        instance, error = submit_task_result(
            worker=request.user,
            instance_id=instance_id,
            nonce=serializer.validated_data["nonce"],
            result=serializer.validated_data["result"],
        )

        if error:
            error_status = {
                "not_found": status.HTTP_404_NOT_FOUND,
                "wrong_worker": status.HTTP_403_FORBIDDEN,
                "worker_inactive": status.HTTP_403_FORBIDDEN,
                "already_submitted": status.HTTP_409_CONFLICT,
                "expired": status.HTTP_410_GONE,
                "invalid_nonce": status.HTTP_403_FORBIDDEN,
            }[error]

            return Response(
                {"detail": error.replace("_", " ").capitalize()},
                status=error_status,
            )

        return Response(
            {
                "instance_id": instance.id,
                "status": instance.status,
                "message": "Result accepted.",
            },
            status=status.HTTP_200_OK,
        )


class WorkerHeartbeatView(APIView):
    authentication_classes = [WorkerHeartbeatAuthentication]
    permission_classes = [IsWorkerAuthenticated]
    throttle_scope = "worker_heartbeat"

    def post(self, request):
        now = timezone.now()

        updated = Worker.objects.filter(
            pk=request.user.pk,
            status__in=(
                Worker.Status.ACTIVE,
                Worker.Status.OFFLINE,
            ),
            owner__is_active=True,
        ).update(
            status=Worker.Status.ACTIVE,
            last_seen_at=now,
            updated_at=now,
        )

        if not updated:
            return Response(
                {"detail": "Worker is not active."},
                status=status.HTTP_403_FORBIDDEN,
            )

        return Response(
            {
                "status": "ok",
                "last_seen_at": now.isoformat(),
            },
            status=status.HTTP_200_OK,
        )
