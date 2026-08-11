from django.contrib import admin

from audit.services import log_event, model_snapshot
from enrollments.access import get_enrollment_access_scope, scope_enrollment_queryset
from enrollments.models import Enrollment
from staff.models import Staff

from .models import EnrollmentTopicProgress


@admin.register(EnrollmentTopicProgress)
class EnrollmentTopicProgressAdmin(admin.ModelAdmin):
    list_display = (
        "enrollment",
        "topic",
        "status",
        "started_at",
        "completed_at",
        "last_trainer",
        "updated_at",
    )
    list_filter = (
        "status",
        "enrollment__branch",
        "enrollment__course",
        "topic__module",
    )
    search_fields = (
        "enrollment__enrollment_code",
        "enrollment__student__student_code",
        "enrollment__student__first_name",
        "enrollment__student__last_name",
        "topic__title",
        "notes",
    )
    list_select_related = (
        "enrollment",
        "enrollment__student",
        "topic",
        "topic__module",
        "last_trainer",
    )
    readonly_fields = ("created_at", "updated_at")

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        scope = get_enrollment_access_scope(request.user)
        if scope.is_global:
            return queryset
        if scope.branch_id is None:
            return queryset.none()
        return queryset.filter(enrollment__branch_id=scope.branch_id)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        scope = get_enrollment_access_scope(request.user)
        if db_field.name == "enrollment":
            kwargs["queryset"] = scope_enrollment_queryset(
                Enrollment.objects.select_related("student", "course", "branch"),
                user=request.user,
            )
        elif db_field.name == "last_trainer" and not scope.is_global:
            kwargs["queryset"] = (
                Staff.objects.filter(branch_id=scope.branch_id)
                if scope.branch_id is not None
                else Staff.objects.none()
            )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        before = {}
        if change:
            before = model_snapshot(
                EnrollmentTopicProgress.objects.get(pk=obj.pk)
            )
        super().save_model(request, obj, form, change)
        log_event(
            action="PROGRESS_UPDATE",
            obj=obj,
            user=request.user,
            description=f"Updated topic progress in admin: {obj}.",
            before_data=before,
            after_data=obj,
        )
