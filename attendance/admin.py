from django.contrib import admin

from enrollments.access import get_enrollment_access_scope

from .models import AttendanceRecord, AttendanceSegment, AttendanceTopic


class ReadOnlyAttendanceAdmin(admin.ModelAdmin):
    branch_lookup = "enrollment__branch_id"

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        scope = get_enrollment_access_scope(request.user)
        if scope.is_global:
            return queryset
        if scope.branch_id is None:
            return queryset.none()
        return queryset.filter(**{self.branch_lookup: scope.branch_id})

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.concrete_fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(ReadOnlyAttendanceAdmin):
    list_display = (
        "date",
        "enrollment",
        "status",
        "source",
        "scheduled_start_snapshot",
        "scheduled_end_snapshot",
        "created_by",
    )
    list_filter = ("date", "status", "source", "enrollment__branch")
    search_fields = (
        "enrollment__enrollment_code",
        "enrollment__student__student_code",
        "enrollment__student__first_name",
        "enrollment__student__last_name",
        "enrollment__student__phone",
    )
    list_select_related = (
        "enrollment__student",
        "enrollment__course",
        "enrollment__branch",
        "created_by",
    )
    date_hierarchy = "date"


@admin.register(AttendanceSegment)
class AttendanceSegmentAdmin(ReadOnlyAttendanceAdmin):
    branch_lookup = "attendance_record__enrollment__branch_id"
    list_display = (
        "attendance_record",
        "check_in",
        "check_out",
        "trainer",
    )
    list_filter = ("attendance_record__date", "attendance_record__enrollment__branch")
    search_fields = (
        "attendance_record__enrollment__enrollment_code",
        "attendance_record__enrollment__student__first_name",
        "attendance_record__enrollment__student__last_name",
        "trainer__staff_code",
    )
    list_select_related = (
        "attendance_record__enrollment__student",
        "trainer",
    )


@admin.register(AttendanceTopic)
class AttendanceTopicAdmin(ReadOnlyAttendanceAdmin):
    branch_lookup = "attendance_record__enrollment__branch_id"
    list_display = ("attendance_record", "topic", "coverage_status")
    list_filter = ("coverage_status", "attendance_record__date")
    search_fields = (
        "attendance_record__enrollment__enrollment_code",
        "topic__title",
        "topic__module__title",
    )
    list_select_related = (
        "attendance_record__enrollment",
        "topic__module__course",
    )
