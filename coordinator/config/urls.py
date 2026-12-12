
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("accounts.urls")),
    path("api/", include("jobs.urls")),
    path("api/worker/", include("scheduler.urls")),
    path("api/admin/fraud/", include("fraud.urls")),
]
