from django.contrib import admin

from .models import Owner, Worker


@admin.register(Owner)
class OwnerAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Worker)
class WorkerAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "owner",
        "status",
        "api_key_prefix",
        "last_seen_at",
        "created_at",
    )
    list_filter = ("status", "owner")
    search_fields = ("name", "owner__name", "api_key_prefix")

    readonly_fields = ("api_key_prefix",)
    exclude = ("api_key_hash",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
