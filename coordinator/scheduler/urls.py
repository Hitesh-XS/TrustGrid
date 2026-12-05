
from django.urls import path

from .views import WorkerLeaseView, WorkerResultView

urlpatterns = [
    path("tasks/lease/", WorkerLeaseView.as_view(), name="task-lease"),
    path(
        "tasks/<int:instance_id>/submit/",
        WorkerResultView.as_view(),
        name="task-submit",
    ),
]
