
from django.urls import path

from .views import WorkerRegistrationView

urlpatterns = [
    path(
        "workers/register/",
        WorkerRegistrationView.as_view(),
        name="worker-register",
    ),
]
