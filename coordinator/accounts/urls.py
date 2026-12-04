
from django.urls import path

from .views import WorkerRegistrationView

urlpatterns = [
    path("", WorkerRegistrationView.as_view(), name="worker-registration"),
]
