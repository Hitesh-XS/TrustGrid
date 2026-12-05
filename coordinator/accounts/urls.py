
from django.urls import path

from .views import WorkerRegistrationView

urlpatterns = [
    path(
        "workers/register/",
        WorkerRegistrationView.as_view(),
        name="worker-register",
    ),
    path(
        "admin/workers/",
        WorkerRegistrationView.as_view(),
        name="admin-worker-register",
    ),
]
