from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.authentication import BasicAuthentication, SessionAuthentication
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from fraud.models import WorkerRiskAssessment
from fraud.reviews import record_worker_risk_review
from fraud.serializers import (
    WorkerRiskAssessmentDetailSerializer,
    WorkerRiskAssessmentListSerializer,
    WorkerRiskReviewCreateSerializer,
    WorkerRiskReviewSerializer,
)


class FraudAdminAPIView(APIView):
    authentication_classes = [
        SessionAuthentication,
        BasicAuthentication,
    ]
    permission_classes = [IsAdminUser]


class WorkerRiskAssessmentListView(FraudAdminAPIView):
    throttle_scope = "fraud_read"

    def get(self, request):
        queryset = WorkerRiskAssessment.objects.select_related(
            "worker",
        ).prefetch_related(
            "reviews",
        )

        risk_level = request.query_params.get("risk_level")
        worker_id = request.query_params.get("worker_id")

        if risk_level:
            valid_levels = {value for value, _ in WorkerRiskAssessment.RiskLevel.choices}

            if risk_level not in valid_levels:
                return Response(
                    {"risk_level": ["Invalid risk level."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            queryset = queryset.filter(risk_level=risk_level)

        if worker_id:
            try:
                worker_id = int(worker_id)
                if worker_id <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                return Response(
                    {"worker_id": ["Must be a positive integer."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            queryset = queryset.filter(worker_id=worker_id)

        serializer = WorkerRiskAssessmentListSerializer(
            queryset,
            many=True,
        )

        return Response(serializer.data)


class WorkerRiskAssessmentDetailView(FraudAdminAPIView):
    throttle_scope = "fraud_read"

    def get(self, request, assessment_id):
        assessment = get_object_or_404(
            WorkerRiskAssessment.objects.select_related(
                "worker",
            ).prefetch_related(
                "reviews__reviewer",
            ),
            pk=assessment_id,
        )

        serializer = WorkerRiskAssessmentDetailSerializer(assessment)

        return Response(serializer.data)


class WorkerRiskReviewCreateView(FraudAdminAPIView):
    throttle_scope = "fraud_review"

    def post(self, request, assessment_id):
        assessment = get_object_or_404(
            WorkerRiskAssessment,
            pk=assessment_id,
        )

        serializer = WorkerRiskReviewCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        review = record_worker_risk_review(
            assessment=assessment,
            reviewer=request.user,
            decision=serializer.validated_data["decision"],
            notes=serializer.validated_data["notes"],
        )

        return Response(
            WorkerRiskReviewSerializer(review).data,
            status=status.HTTP_201_CREATED,
        )
