from django.contrib import admin

from audit.services import log_event, model_snapshot

from .access import branches_for_user, scope_student_queryset
from .forms import StudentCategoryForm
from .models import Student, StudentCategory


@admin.register(StudentCategory)
class StudentCategoryAdmin(admin.ModelAdmin):
    form = StudentCategoryForm
    list_display = ("name", "is_active", "updated_at")
    list_filter = ("is_active",)
    search_fields = ("name",)
    readonly_fields = ("created_at", "updated_at")

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = (
        "student_code",
        "full_name_display",
        "phone",
        "category",
        "branch",
        "status",
        "joining_date",
    )
    list_filter = ("status", "category", "branch", "gender")
    search_fields = (
        "student_code",
        "reference_number",
        "first_name",
        "last_name",
        "phone",
        "alternate_phone",
        "email",
    )
    readonly_fields = ("student_code", "created_at", "updated_at")
    list_select_related = ("category", "branch")
    date_hierarchy = "joining_date"

    @admin.display(description="Student", ordering="first_name")
    def full_name_display(self, obj):
        return obj.full_name

    def get_queryset(self, request):
        return scope_student_queryset(super().get_queryset(request), request.user)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "branch":
            kwargs["queryset"] = branches_for_user(request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        before = model_snapshot(Student.objects.get(pk=obj.pk)) if change else {}
        super().save_model(request, obj, form, change)
        log_event(
            action="STUDENT_UPDATE" if change else "STUDENT_CREATE",
            obj=obj,
            user=request.user,
            description=(
                f"{'Updated' if change else 'Created'} student "
                f"{obj.student_code} in admin."
            ),
            before_data=before,
            after_data=obj,
        )

    def has_delete_permission(self, request, obj=None):
        return False
