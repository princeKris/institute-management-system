from django.contrib import admin

from .models import Course, CourseModule, CourseTopic


class NoHardDeleteAdminMixin:
    """Historical academic structures are deactivated, not deleted."""

    def has_delete_permission(self, request, obj=None):
        return False


class CourseModuleInline(NoHardDeleteAdminMixin, admin.TabularInline):
    model = CourseModule
    fields = ("sequence", "title", "is_active")
    extra = 0
    show_change_link = True


class CourseTopicInline(NoHardDeleteAdminMixin, admin.TabularInline):
    model = CourseTopic
    fields = ("sequence", "title", "estimated_hours", "is_active")
    extra = 0
    show_change_link = True


@admin.register(Course)
class CourseAdmin(NoHardDeleteAdminMixin, admin.ModelAdmin):
    list_display = (
        "course_code",
        "name",
        "planned_training_hours",
        "default_fee",
        "is_active",
        "updated_at",
    )
    list_filter = ("is_active",)
    search_fields = ("course_code", "name", "description")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("name", "course_code")
    inlines = (CourseModuleInline,)


@admin.register(CourseModule)
class CourseModuleAdmin(NoHardDeleteAdminMixin, admin.ModelAdmin):
    list_display = ("title", "course", "sequence", "is_active", "updated_at")
    list_filter = ("is_active", "course")
    search_fields = ("title", "description", "course__course_code", "course__name")
    readonly_fields = ("created_at", "updated_at")
    list_select_related = ("course",)
    ordering = ("course", "sequence")
    inlines = (CourseTopicInline,)


@admin.register(CourseTopic)
class CourseTopicAdmin(NoHardDeleteAdminMixin, admin.ModelAdmin):
    list_display = (
        "title",
        "module",
        "sequence",
        "estimated_hours",
        "is_active",
        "updated_at",
    )
    list_filter = ("is_active", "module__course")
    search_fields = (
        "title",
        "description",
        "module__title",
        "module__course__course_code",
        "module__course__name",
    )
    readonly_fields = ("created_at", "updated_at")
    list_select_related = ("module", "module__course")
    ordering = ("module__course", "module__sequence", "sequence")
