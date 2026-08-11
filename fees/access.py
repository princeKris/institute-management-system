from enrollments.access import (
    branches_for_user,
    get_enrollment_access_scope,
)


def _requested_branch_id(branch):
    if branch is None or branch == "":
        return None
    return getattr(branch, "pk", branch)


def scope_fee_account_queryset(queryset, user=None, branch=None):
    scope = get_enrollment_access_scope(user)
    if not scope.is_global:
        if scope.branch_id is None:
            return queryset.none()
        queryset = queryset.filter(enrollment__branch_id=scope.branch_id)

    branch_id = _requested_branch_id(branch)
    if branch_id is not None:
        queryset = queryset.filter(enrollment__branch_id=branch_id)
    return queryset


def scope_payment_queryset(queryset, user=None, branch=None):
    scope = get_enrollment_access_scope(user)
    if not scope.is_global:
        if scope.branch_id is None:
            return queryset.none()
        queryset = queryset.filter(
            fee_account__enrollment__branch_id=scope.branch_id
        )

    branch_id = _requested_branch_id(branch)
    if branch_id is not None:
        queryset = queryset.filter(
            fee_account__enrollment__branch_id=branch_id
        )
    return queryset


def scope_installment_queryset(queryset, user=None, branch=None):
    scope = get_enrollment_access_scope(user)
    if not scope.is_global:
        if scope.branch_id is None:
            return queryset.none()
        queryset = queryset.filter(
            fee_account__enrollment__branch_id=scope.branch_id
        )

    branch_id = _requested_branch_id(branch)
    if branch_id is not None:
        queryset = queryset.filter(
            fee_account__enrollment__branch_id=branch_id
        )
    return queryset


__all__ = (
    "branches_for_user",
    "get_enrollment_access_scope",
    "scope_fee_account_queryset",
    "scope_installment_queryset",
    "scope_payment_queryset",
)
