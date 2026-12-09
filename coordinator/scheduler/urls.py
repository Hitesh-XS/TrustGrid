
from django.urls import path

from .views import (
    WorkerHeartbeatView,
    WorkerLeaseView,
    WorkerResultView,
)

urlpatterns = [
    path("heartbeat/", WorkerHeartbeatView.as_view(), name="worker-heartbeat"),
    path("tasks/lease/", WorkerLeaseView.as_view(), name="task-lease"),
    path(
        "tasks/<int:instance_id>/submit/",
        WorkerResultView.as_view(),
        name="task-submit",
    ),
]
