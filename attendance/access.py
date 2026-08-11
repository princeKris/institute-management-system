from enrollments.access import (
    branches_for_user,
    get_enrollment_access_scope,
    scope_enrollment_queryset,
)
from enrollments.models import Enrollment


def enrollments_for_user(user):
    return scope_enrollment_queryset(Enrollment.objects.all(), user=user)


def scope_attendance_queryset(queryset, user):
    scope = get_enrollment_access_scope(user)
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(enrollment__branch_id=scope.branch_id)


def scope_segment_queryset(queryset, user):
    scope = get_enrollment_access_scope(user)
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(attendance_record__enrollment__branch_id=scope.branch_id)


def scope_topic_queryset(queryset, user):
    scope = get_enrollment_access_scope(user)
    if scope.is_global:
        return queryset
    if scope.branch_id is None:
        return queryset.none()
    return queryset.filter(attendance_record__enrollment__branch_id=scope.branch_id)


__all__ = (
    "branches_for_user",
    "enrollments_for_user",
    "scope_attendance_queryset",
    "scope_segment_queryset",
    "scope_topic_queryset",
)
