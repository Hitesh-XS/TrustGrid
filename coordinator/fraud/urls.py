
from django.urls import path

from fraud.views import (
    WorkerRiskAssessmentDetailView,
    WorkerRiskAssessmentListView,
    WorkerRiskReviewCreateView,
)

urlpatterns = [
    path(
        "assessments/",
        WorkerRiskAssessmentListView.as_view(),
        name="fraud-assessment-list",
    ),
    path(
        "assessments/<int:assessment_id>/",
        WorkerRiskAssessmentDetailView.as_view(),
        name="fraud-assessment-detail",
    ),
    path(
        "assessments/<int:assessment_id>/reviews/",
        WorkerRiskReviewCreateView.as_view(),
        name="fraud-review-create",
    ),
]
