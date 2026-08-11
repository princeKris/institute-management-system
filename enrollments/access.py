from dataclasses import dataclass

from core.access_roles import BRANCH_SCOPED_GROUPS, SUPER_ADMINISTRATOR_GROUP
from core.models import Branch


@dataclass(frozen=True, slots=True)
class EnrollmentAccessScope:
    is_global: bool
    branch_id: int | None = None


def get_enrollment_access_scope(user):
    if user is None:
        return EnrollmentAccessScope(is_global=True)
    if not user.is_authenticated:
        return EnrollmentAccessScope(is_global=False)
    if user.is_superuser:
        return EnrollmentAccessScope(is_global=True)

    group_names = set(user.groups.values_list("name", flat=True))
    if SUPER_ADMINISTRATOR_GROUP in group_names:
        return EnrollmentAccessScope(is_global=True)
    if group_names.isdisjoint(BRANCH_SCOPED_GROUPS):
        return EnrollmentAccessScope(is_global=True)

    staff_profile = getattr(user, "staff_profile", None)
    if staff_profile is None:
        return EnrollmentAccessScope(is_global=False)
    return EnrollmentAccessScope(
        is_global=False,
        branch_id=staff_profile.branch_id,
    )


def scope_enrollment_queryset(queryset, user=None, branch=None):
    scope = get_enrollment_access_scope(user)
    if not scope.is_global:
        if scope.branch_id is None:
            return queryset.none()
        queryset = queryset.filter(branch_id=scope.branch_id)

    if branch is not None and branch != "":
        branch_id = getattr(branch, "pk", branch)
        queryset = queryset.filter(branch_id=branch_id)
    return queryset


def branches_for_user(user):
    scope = get_enrollment_access_scope(user)
    queryset = Branch.objects.all()
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(pk=scope.branch_id)
