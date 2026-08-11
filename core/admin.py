from django.contrib import admin

from staff.access import get_staff_branch_scope

from .models import Branch


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ("branch_code", "branch_name", "phone", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("branch_code", "branch_name", "phone", "email")
    readonly_fields = ("created_at", "updated_at")

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        scope = get_staff_branch_scope(request.user)
        if not scope.restricted:
            return queryset
        if scope.branch_id is None:
            return queryset.none()
        return queryset.filter(pk=scope.branch_id)

    def has_add_permission(self, request):
        scope = get_staff_branch_scope(request.user)
        if scope.restricted:
            return False
        return super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False
