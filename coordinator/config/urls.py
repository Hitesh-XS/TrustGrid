from django.contrib import admin
from django.urls import include, path

from config.health import health_check

urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("admin/", admin.site.urls),
    path("api/", include("accounts.urls")),
    path("api/", include("jobs.urls")),
    path("api/worker/", include("scheduler.urls")),
    path("api/admin/fraud/", include("fraud.urls")),
]
