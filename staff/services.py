from django.core.exceptions import PermissionDenied
from django.db import transaction

from audit.services import log_event, model_snapshot

from .access import can_manage_protected_logins, is_protected_login
from .models import Staff


@transaction.atomic
def set_staff_active(*, staff_id, active, actor=None):
    """Set staff status safely and disable a linked login on deactivation.

    Reactivation deliberately does not enable a login account. Account access is a
    separate security decision and should be restored by an authorized user.
    """
    staff_member = (
        Staff.objects.select_for_update().select_related("user").get(pk=staff_id)
    )
    before = model_snapshot(staff_member)
    target_status = Staff.Status.ACTIVE if active else Staff.Status.INACTIVE

    if (
        not active
        and actor is not None
        and is_protected_login(staff_member.user)
        and not can_manage_protected_logins(actor)
    ):
        raise PermissionDenied(
            "Account-management permission is required to deactivate this staff member."
        )

    if staff_member.status != target_status:
        staff_member.status = target_status
        staff_member.save(update_fields=("status", "updated_at"))

    if not active and staff_member.user_id and staff_member.user.is_active:
        staff_member.user.is_active = False
        staff_member.user.save(update_fields=("is_active",))

    if before.get("status") != staff_member.status:
        log_event(
            action="STAFF_STATUS_CHANGE",
            obj=staff_member,
            user=actor,
            description=(
                f"{'Reactivated' if active else 'Deactivated'} staff member "
                f"{staff_member.staff_code}."
            ),
            before_data=before,
            after_data=staff_member,
        )

    return staff_member
