from django.contrib import admin

from audit.services import log_event, model_snapshot
from fees.services import create_fee_account, sync_fee_account_from_enrollment

from .access import get_enrollment_access_scope, scope_enrollment_queryset
from .forms import EnrollmentForm
from .models import (
    Enrollment,
    ScheduleException,
    ScheduleTemplate,
    ScheduleTemplateRow,
    StudentSchedule,
)


class NoHardDeleteAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


class EnrollmentBranchScopeAdmin:
    enrollment_lookup = ""

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        scope = get_enrollment_access_scope(request.user)
        if scope.is_global:
            return queryset
        if scope.branch_id is None:
            return queryset.none()
        lookup = f"{self.enrollment_lookup}branch_id"
        return queryset.filter(**{lookup: scope.branch_id})

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "enrollment":
            kwargs["queryset"] = scope_enrollment_queryset(
                Enrollment.objects.select_related("student", "course", "branch"),
                user=request.user,
            )
        elif db_field.name == "source_schedule":
            visible_enrollments = scope_enrollment_queryset(
                Enrollment.objects.all(),
                user=request.user,
            )
            kwargs["queryset"] = StudentSchedule.objects.filter(
                enrollment__in=visible_enrollments
            ).select_related("enrollment__student", "enrollment__course")
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


@admin.register(Enrollment)
class EnrollmentAdmin(EnrollmentBranchScopeAdmin, NoHardDeleteAdmin):
    form = EnrollmentForm
    list_display = (
        "enrollment_code",
        "student",
        "course",
        "branch",
        "status",
        "join_date",
        "final_fee",
        "certificate_status",
    )
    list_filter = ("status", "certificate_status", "branch", "course")
    search_fields = (
        "enrollment_code",
        "student__student_code",
        "student__first_name",
        "student__last_name",
        "student__phone",
        "course__course_code",
        "course__name",
        "certificate_number",
    )
    list_select_related = ("student", "course", "branch", "primary_trainer")
    readonly_fields = ("enrollment_code", "final_fee", "created_at", "updated_at")
    date_hierarchy = "join_date"

    def get_form(self, request, obj=None, **kwargs):
        base_form = super().get_form(request, obj, **kwargs)

        class RequestEnrollmentForm(base_form):
            def __init__(self, *args, **form_kwargs):
                form_kwargs["user"] = request.user
                super().__init__(*args, **form_kwargs)

        return RequestEnrollmentForm

    def save_model(self, request, obj, form, change):
        before = model_snapshot(Enrollment.objects.get(pk=obj.pk)) if change else {}
        super().save_model(request, obj, form, change)
        if change:
            sync_fee_account_from_enrollment(obj, actor=request.user)
            action = "ENROLLMENT_UPDATE"
            description = f"Updated enrollment {obj.enrollment_code} in admin."
        else:
            create_fee_account(obj, actor=request.user)
            action = "ENROLLMENT_CREATE"
            description = f"Created enrollment {obj.enrollment_code} in admin."
        log_event(
            action=action,
            obj=obj,
            user=request.user,
            description=description,
            before_data=before,
            after_data=obj,
        )


@admin.register(StudentSchedule)
class StudentScheduleAdmin(EnrollmentBranchScopeAdmin, NoHardDeleteAdmin):
    enrollment_lookup = "enrollment__"
    list_display = (
        "enrollment",
        "day_of_week",
        "start_time",
        "end_time",
        "effective_from",
        "effective_until",
        "is_active",
    )
    list_filter = ("is_active", "day_of_week", "enrollment__branch")
    search_fields = (
        "enrollment__enrollment_code",
        "enrollment__student__student_code",
        "enrollment__student__first_name",
        "enrollment__student__last_name",
    )
    list_select_related = ("enrollment", "enrollment__student")
    readonly_fields = ("created_at", "updated_at")

    def save_model(self, request, obj, form, change):
        before = (
            model_snapshot(StudentSchedule.objects.get(pk=obj.pk))
            if change
            else {}
        )
        super().save_model(request, obj, form, change)
        log_event(
            action="SCHEDULE_UPDATE" if change else "SCHEDULE_CREATE",
            obj=obj,
            user=request.user,
            description=(
                f"{'Updated' if change else 'Created'} recurring schedule "
                f"for {obj.enrollment.enrollment_code} in admin."
            ),
            before_data=before,
            after_data=obj,
        )


@admin.register(ScheduleException)
class ScheduleExceptionAdmin(EnrollmentBranchScopeAdmin, NoHardDeleteAdmin):
    enrollment_lookup = "enrollment__"
    list_display = (
        "enrollment",
        "exception_type",
        "source_schedule",
        "original_date",
        "target_date",
        "is_active",
        "created_by",
    )
    list_filter = ("exception_type", "is_active", "enrollment__branch")
    search_fields = (
        "enrollment__enrollment_code",
        "enrollment__student__student_code",
        "reason",
    )
    list_select_related = (
        "enrollment",
        "enrollment__student",
        "source_schedule",
        "created_by",
    )
    readonly_fields = ("created_by", "created_at", "updated_at")

    def save_model(self, request, obj, form, change):
        before = (
            model_snapshot(ScheduleException.objects.get(pk=obj.pk))
            if change
            else {}
        )
        if not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
        log_event(
            action="EXCEPTION_UPDATE" if change else "EXCEPTION_CREATE",
            obj=obj,
            user=request.user,
            description=(
                f"{'Updated' if change else 'Created'} schedule exception "
                f"for {obj.enrollment.enrollment_code} in admin."
            ),
            before_data=before,
            after_data=obj,
        )


class ScheduleTemplateRowInline(admin.TabularInline):
    model = ScheduleTemplateRow
    extra = 0
    can_delete = False


@admin.register(ScheduleTemplate)
class ScheduleTemplateAdmin(NoHardDeleteAdmin):
    list_display = ("name", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("name", "description")
    readonly_fields = ("created_at", "updated_at")
    inlines = (ScheduleTemplateRowInline,)


@admin.register(ScheduleTemplateRow)
class ScheduleTemplateRowAdmin(NoHardDeleteAdmin):
    list_display = (
        "template",
        "sequence",
        "day_of_week",
        "start_time",
        "end_time",
        "is_active",
    )
    list_filter = ("is_active", "day_of_week", "template")
    list_select_related = ("template",)
    readonly_fields = ("created_at", "updated_at")
