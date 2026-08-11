from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q

from audit.services import log_event, model_snapshot

from .access import (
    can_manage_protected_logins,
    get_staff_branch_scope,
    is_protected_login,
)
from .models import Staff
from .services import set_staff_active


@admin.register(Staff)
class StaffAdmin(admin.ModelAdmin):
    list_display = (
        "staff_code",
        "display_name",
        "designation",
        "branch",
        "status",
        "user",
    )
    list_filter = ("status", "branch", "designation")
    search_fields = (
        "staff_code",
        "first_name",
        "last_name",
        "phone",
        "email",
        "user__username",
    )
    list_select_related = ("branch", "user")
    readonly_fields = ("status", "created_at", "updated_at")
    actions = ("deactivate_selected", "reactivate_selected")
    fieldsets = (
        (
            "Identity",
            {"fields": ("staff_code", "first_name", "last_name", "photo")},
        ),
        (
            "Contact",
            {"fields": ("phone", "email", "address")},
        ),
        (
            "Employment",
            {
                "fields": (
                    "designation",
                    "joining_date",
                    "qualification",
                    "specialization",
                    "branch",
                    "user",
                    "status",
                )
            },
        ),
        (
            "Record information",
            {"fields": ("created_at", "updated_at"), "classes": ("collapse",)},
        ),
    )

    @admin.display(description="Name", ordering="first_name")
    def display_name(self, obj):
        return obj.full_name

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        return get_staff_branch_scope(request.user).apply_to_staff(queryset)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        scope = get_staff_branch_scope(request.user)
        if db_field.name == "branch":
            kwargs["queryset"] = scope.apply_to_branches(db_field.remote_field.model.objects.all())
        elif db_field.name == "user":
            queryset = db_field.remote_field.model.objects.all()
            if scope.restricted:
                if scope.branch_id is None:
                    queryset = queryset.none()
                else:
                    queryset = queryset.filter(
                        Q(staff_profile__branch_id=scope.branch_id)
                        | Q(staff_profile__isnull=True)
                    )
            if not can_manage_protected_logins(request.user):
                queryset = queryset.filter(
                    is_superuser=False,
                )
                queryset = queryset.exclude(groups__name="Super Administrator")
            kwargs["queryset"] = queryset.distinct()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if not request.user.has_perm("auth.change_user") or (
            obj
            and is_protected_login(obj.user)
            and not can_manage_protected_logins(request.user)
        ):
            fields.append("user")
        return tuple(fields)

    def has_add_permission(self, request):
        scope = get_staff_branch_scope(request.user)
        if scope.restricted and scope.branch_id is None:
            return False
        return super().has_add_permission(request)

    def save_model(self, request, obj, form, change):
        before = model_snapshot(Staff.objects.get(pk=obj.pk)) if change else {}
        super().save_model(request, obj, form, change)
        log_event(
            action="STAFF_UPDATE" if change else "STAFF_CREATE",
            obj=obj,
            user=request.user,
            description=(
                f"{'Updated' if change else 'Created'} staff member "
                f"{obj.staff_code} in admin."
            ),
            before_data=before,
            after_data=obj,
        )

    @admin.action(description="Deactivate selected staff")
    def deactivate_selected(self, request, queryset):
        count = 0
        protected = 0
        for staff_member in queryset:
            if staff_member.is_active:
                try:
                    set_staff_active(
                        staff_id=staff_member.pk,
                        active=False,
                        actor=request.user,
                    )
                    count += 1
                except PermissionDenied:
                    protected += 1
        self.message_user(
            request,
            f"Deactivated {count} staff record(s) and their linked login accounts."
            + (f" Skipped {protected} protected account(s)." if protected else ""),
            messages.SUCCESS,
        )

    @admin.action(description="Reactivate selected staff (login remains disabled)")
    def reactivate_selected(self, request, queryset):
        count = 0
        for staff_member in queryset:
            if not staff_member.is_active:
                set_staff_active(
                    staff_id=staff_member.pk,
                    active=True,
                    actor=request.user,
                )
                count += 1
        self.message_user(
            request,
            f"Reactivated {count} staff record(s). Linked login accounts were not enabled.",
            messages.SUCCESS,
        )

    def has_delete_permission(self, request, obj=None):
        return False
