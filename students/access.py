from dataclasses import dataclass

from core.access_roles import BRANCH_SCOPED_GROUPS, SUPER_ADMINISTRATOR_GROUP
from core.models import Branch


@dataclass(frozen=True, slots=True)
class StudentAccessScope:
    is_global: bool
    branch_id: int | None = None


def get_student_access_scope(user):
    """Resolve the student's branch boundary for one authenticated user.

    Direct-permission users who are not assigned an operational role stay global;
    this supports bespoke roles and keeps authorization separate from branch scope.
    Operational users without Staff profiles deliberately receive an empty scope.
    """
    if user is None:
        return StudentAccessScope(is_global=True)
    if not user.is_authenticated:
        return StudentAccessScope(is_global=False)
    if user.is_superuser:
        return StudentAccessScope(is_global=True)

    group_names = set(user.groups.values_list("name", flat=True))
    if SUPER_ADMINISTRATOR_GROUP in group_names:
        return StudentAccessScope(is_global=True)
    if group_names.isdisjoint(BRANCH_SCOPED_GROUPS):
        return StudentAccessScope(is_global=True)

    staff_profile = getattr(user, "staff_profile", None)
    if staff_profile is None:
        return StudentAccessScope(is_global=False)
    return StudentAccessScope(is_global=False, branch_id=staff_profile.branch_id)


def scope_student_queryset(queryset, user):
    scope = get_student_access_scope(user)
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(branch_id=scope.branch_id)


def branches_for_user(user):
    scope = get_student_access_scope(user)
    queryset = Branch.objects.all()
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(pk=scope.branch_id)
