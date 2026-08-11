from dataclasses import dataclass

from django.core.exceptions import ObjectDoesNotExist

from core.access_roles import BRANCH_SCOPED_GROUPS, SUPER_ADMINISTRATOR_GROUP

STAFF_ACCESS_GROUPS = BRANCH_SCOPED_GROUPS | {SUPER_ADMINISTRATOR_GROUP}


def is_protected_login(user):
    """Return whether a login belongs to the global administrator tier."""
    return bool(
        user
        and (
            user.is_superuser
            or user.groups.filter(name=SUPER_ADMINISTRATOR_GROUP).exists()
        )
    )


def can_manage_protected_logins(user):
    """Require both account authority and a global administrator identity."""
    return bool(
        user
        and getattr(user, "is_authenticated", False)
        and user.has_perm("auth.change_user")
        and (
            user.is_superuser
            or user.groups.filter(name=SUPER_ADMINISTRATOR_GROUP).exists()
        )
    )


@dataclass(frozen=True)
class StaffBranchScope:
    restricted: bool
    branch_id: int | None = None

    def apply_to_staff(self, queryset):
        if not self.restricted:
            return queryset
        if self.branch_id is None:
            return queryset.none()
        return queryset.filter(branch_id=self.branch_id)

    def apply_to_branches(self, queryset):
        if not self.restricted:
            return queryset
        if self.branch_id is None:
            return queryset.none()
        return queryset.filter(pk=self.branch_id)


def get_staff_branch_scope(user):
    """Return the staff data scope dictated by the user's operational role.

    Superusers and members of Super Administrator are global. The four named
    operational groups are branch-scoped and need a linked Staff profile. Users
    granted permissions directly, without one of those groups, remain global.
    """
    if user.is_superuser:
        return StaffBranchScope(restricted=False)

    group_names = set(
        user.groups.filter(name__in=STAFF_ACCESS_GROUPS).values_list(
            "name", flat=True
        )
    )
    if SUPER_ADMINISTRATOR_GROUP in group_names:
        return StaffBranchScope(restricted=False)
    if not group_names.intersection(BRANCH_SCOPED_GROUPS):
        return StaffBranchScope(restricted=False)

    try:
        profile = user.staff_profile
    except ObjectDoesNotExist:
        return StaffBranchScope(restricted=True)
    return StaffBranchScope(restricted=True, branch_id=profile.branch_id)
