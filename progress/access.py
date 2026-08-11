from enrollments.access import (
    branches_for_user,
    get_enrollment_access_scope,
    scope_enrollment_queryset,
)

from .models import EnrollmentTopicProgress


def scope_progress_queryset(queryset=None, *, user=None, branch=None):
    queryset = queryset if queryset is not None else EnrollmentTopicProgress.objects.all()
    enrollment_queryset = scope_enrollment_queryset(
        queryset.model._meta.get_field("enrollment").related_model.objects.all(),
        user=user,
        branch=branch,
    )
    return queryset.filter(enrollment__in=enrollment_queryset)


__all__ = (
    "branches_for_user",
    "get_enrollment_access_scope",
    "scope_enrollment_queryset",
    "scope_progress_queryset",
)
