from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import DecimalField, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from audit.services import log_event, model_snapshot
from enrollments.models import Enrollment

from .access import scope_fee_account_queryset
from .models import FeeAccount, FeeInstallment, MONEY_ZERO, Payment


DUE_SOON_DAYS = 7
AGGREGATE_MONEY_FIELD = DecimalField(max_digits=14, decimal_places=2)


class CollectionState:
    PAID = "PAID"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    UNPAID = "UNPAID"


class DueState:
    SETTLED = "SETTLED"
    OVERDUE = "OVERDUE"
    DUE_TODAY = "DUE_TODAY"
    DUE_SOON = "DUE_SOON"
    UPCOMING = "UPCOMING"
    NO_PLAN = "NO_PLAN"


@dataclass(frozen=True, slots=True)
class InstallmentState:
    installment: FeeInstallment
    allocated_amount: Decimal
    outstanding_amount: Decimal
    collection_state: str
    due_state: str


@dataclass(frozen=True, slots=True)
class AccountDueSummary:
    state: str
    overdue: bool
    due_today: bool
    due_soon: bool
    installments: tuple[InstallmentState, ...]


@dataclass(frozen=True, slots=True)
class VoidPaymentResult:
    payment: Payment
    changed: bool


def _require_actor_permission(actor, permission):
    if (
        actor is None
        or not getattr(actor, "is_authenticated", False)
        or not getattr(actor, "is_active", False)
        or not actor.has_perm(permission)
    ):
        raise PermissionDenied


def _decimal_amount(value, field_name="amount"):
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({field_name: "Enter a valid monetary amount."})
    if not amount.is_finite():
        raise ValidationError({field_name: "Enter a finite monetary amount."})
    return amount


def _active_paid_total(account):
    return account.payments.filter(status=Payment.Status.ACTIVE).aggregate(
        total=Coalesce(
            Sum("amount"),
            Value(MONEY_ZERO),
            output_field=AGGREGATE_MONEY_FIELD,
        )
    )["total"]


def _safe_payment_snapshot(payment):
    return model_snapshot(payment, exclude={"reference_number", "notes"})


def _safe_installment_snapshot(installment):
    return model_snapshot(installment, exclude={"notes"})


def create_fee_account(enrollment, *, actor=None):
    """Create or return the financial snapshot for one Enrollment.

    Supported enrollment creation paths should call this in their own outer
    transaction. The inner transaction keeps direct callers safe as well.
    """

    if enrollment is None or enrollment.pk is None:
        raise ValueError("A saved enrollment is required.")

    with transaction.atomic():
        locked_enrollment = Enrollment.objects.select_for_update().get(
            pk=enrollment.pk
        )
        try:
            account = FeeAccount.objects.get(enrollment=locked_enrollment)
        except FeeAccount.DoesNotExist:
            account = FeeAccount(
                enrollment=locked_enrollment,
                agreed_fee=locked_enrollment.agreed_fee,
                discount_amount=locked_enrollment.discount_amount,
                final_fee=locked_enrollment.final_fee,
            )
            account.full_clean()
            account.save(force_insert=True)
            log_event(
                action="FEE_ACCOUNT_CREATE",
                obj=account,
                user=actor,
                description=(
                    f"Created fee account for "
                    f"{locked_enrollment.enrollment_code}."
                ),
                after_data=account,
            )
        return account


def validate_enrollment_fee_terms_change(
    enrollment,
    *,
    agreed_fee,
    discount_amount,
):
    """Reject an Enrollment form change that would fork its fee snapshot."""

    if enrollment is None or enrollment.pk is None:
        return
    try:
        account = FeeAccount.objects.get(enrollment_id=enrollment.pk)
    except FeeAccount.DoesNotExist:
        return

    agreed_fee = _decimal_amount(agreed_fee, "agreed_fee")
    discount_amount = _decimal_amount(discount_amount, "discount_amount")
    if (
        account.agreed_fee == agreed_fee
        and account.discount_amount == discount_amount
    ):
        return
    if account.payments.exists():
        raise ValidationError(
            {
                "agreed_fee": (
                    "Fee terms are frozen after the first receipt is issued. "
                    "Void/reissue payments or introduce an audited adjustment "
                    "workflow instead of rewriting history."
                )
            }
        )
    if account.installments.exists():
        raise ValidationError(
            {
                "agreed_fee": (
                    "Remove or replace the installment plan before changing "
                    "the enrollment fee terms."
                )
            }
        )


def sync_fee_account_from_enrollment(enrollment, *, actor=None):
    """Synchronize an allowed pre-receipt Enrollment pricing correction.

    Call this inside the same outer transaction that saves Enrollment. It is
    deliberately authoritative even when form validation was bypassed.
    """

    if enrollment is None or enrollment.pk is None:
        raise ValueError("A saved enrollment is required.")
    with transaction.atomic():
        locked_enrollment = Enrollment.objects.select_for_update().get(
            pk=enrollment.pk
        )
        account = (
            FeeAccount.objects.select_for_update()
            .filter(enrollment=locked_enrollment)
            .first()
        )
        if account is None:
            return create_fee_account(locked_enrollment, actor=actor)
        if (
            account.agreed_fee == locked_enrollment.agreed_fee
            and account.discount_amount == locked_enrollment.discount_amount
            and account.final_fee == locked_enrollment.final_fee
        ):
            return account

        validate_enrollment_fee_terms_change(
            locked_enrollment,
            agreed_fee=locked_enrollment.agreed_fee,
            discount_amount=locked_enrollment.discount_amount,
        )
        before = model_snapshot(account)
        account.agreed_fee = locked_enrollment.agreed_fee
        account.discount_amount = locked_enrollment.discount_amount
        account.final_fee = locked_enrollment.final_fee
        account.full_clean()
        account.save(
            update_fields=(
                "agreed_fee",
                "discount_amount",
                "final_fee",
                "updated_at",
            )
        )
        log_event(
            action="FEE_TERMS_UPDATE",
            obj=account,
            user=actor,
            description=(
                f"Updated fee terms for "
                f"{locked_enrollment.enrollment_code} before receipt issue."
            ),
            before_data=before,
            after_data=account,
        )
        return account


def record_payment(
    fee_account,
    *,
    amount,
    payment_date,
    payment_mode,
    actor,
    reference_number="",
    notes="",
):
    _require_actor_permission(actor, "fees.add_payment")
    account_id = getattr(fee_account, "pk", fee_account)
    amount = _decimal_amount(amount)

    with transaction.atomic():
        account = (
            scope_fee_account_queryset(
                FeeAccount.objects.select_for_update(),
                user=actor,
            )
            .select_related(
                "enrollment__student",
                "enrollment__course",
                "enrollment__branch",
            )
            .filter(pk=account_id)
            .first()
        )
        if account is None:
            raise PermissionDenied

        paid_before = _active_paid_total(account)
        balance_before = account.final_fee - paid_before
        if amount <= MONEY_ZERO:
            raise ValidationError(
                {"amount": "Payment amount must be greater than zero."}
            )
        if balance_before <= MONEY_ZERO:
            raise ValidationError(
                {"amount": "This fee account has no outstanding balance."}
            )
        if amount > balance_before:
            raise ValidationError(
                {
                    "amount": (
                        f"Payment cannot exceed the outstanding balance of "
                        f"{balance_before:.2f}."
                    )
                }
            )

        payment = Payment(
            fee_account=account,
            payment_date=payment_date,
            amount=amount,
            payment_mode=payment_mode,
            reference_number=reference_number,
            received_by=actor,
            notes=notes,
        )
        payment.full_clean()
        payment.save(force_insert=True)
        paid_after = paid_before + payment.amount
        log_event(
            action="PAYMENT_CREATE",
            obj=payment,
            user=actor,
            description=(
                f"Recorded receipt {payment.receipt_number} for "
                f"{account.enrollment.enrollment_code}."
            ),
            before_data={
                "fee_account": account.pk,
                "paid_total": paid_before,
                "balance": balance_before,
            },
            after_data={
                **_safe_payment_snapshot(payment),
                "paid_total": paid_after,
                "balance": account.final_fee - paid_after,
            },
        )
        return payment


def void_payment(payment, *, actor, reason):
    _require_actor_permission(actor, "fees.void_payment")
    payment_id = getattr(payment, "pk", payment)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required to void a payment."})

    with transaction.atomic():
        visible_payment = (
            Payment.objects.filter(pk=payment_id)
            .filter(
                fee_account__in=scope_fee_account_queryset(
                    FeeAccount.objects.all(),
                    user=actor,
                )
            )
            .values("fee_account_id")
            .first()
        )
        if visible_payment is None:
            raise PermissionDenied

        account = FeeAccount.objects.select_for_update().get(
            pk=visible_payment["fee_account_id"]
        )
        locked_payment = (
            Payment.objects.select_for_update()
            .select_related(
                "fee_account__enrollment__student",
                "fee_account__enrollment__course",
                "received_by",
                "voided_by",
            )
            .get(pk=payment_id, fee_account=account)
        )
        if locked_payment.status == Payment.Status.VOID:
            return VoidPaymentResult(payment=locked_payment, changed=False)

        paid_before = _active_paid_total(account)
        balance_before = account.final_fee - paid_before
        before = _safe_payment_snapshot(locked_payment)
        locked_payment.status = Payment.Status.VOID
        locked_payment.void_reason = reason
        locked_payment.voided_by = actor
        locked_payment.voided_at = timezone.now()
        locked_payment.full_clean()
        locked_payment.save(
            update_fields=("status", "void_reason", "voided_by", "voided_at")
        )
        paid_after = paid_before - locked_payment.amount
        log_event(
            action="PAYMENT_VOID",
            obj=locked_payment,
            user=actor,
            description=(
                f"Voided receipt {locked_payment.receipt_number} for "
                f"{account.enrollment.enrollment_code}."
            ),
            before_data={
                **before,
                "paid_total": paid_before,
                "balance": balance_before,
            },
            after_data={
                **_safe_payment_snapshot(locked_payment),
                "paid_total": paid_after,
                "balance": account.final_fee - paid_after,
            },
        )
        return VoidPaymentResult(payment=locked_payment, changed=True)


def replace_installment_plan(fee_account, items, *, actor):
    account_id = getattr(fee_account, "pk", fee_account)
    items = list(items)

    with transaction.atomic():
        account = (
            scope_fee_account_queryset(
                FeeAccount.objects.select_for_update(),
                user=actor,
            )
            .select_related("enrollment")
            .filter(pk=account_id)
            .first()
        )
        if account is None:
            raise PermissionDenied

        has_existing = account.installments.exists()
        required_permission = (
            "fees.change_feeinstallment"
            if has_existing
            else "fees.add_feeinstallment"
        )
        _require_actor_permission(actor, required_permission)
        if account.payments.exists():
            raise ValidationError(
                "The installment plan is frozen after the first receipt is issued."
            )

        installments = []
        previous_due_date = None
        total = MONEY_ZERO
        errors = []
        for number, item in enumerate(items, start=1):
            getter = item.get if hasattr(item, "get") else lambda key, default=None: getattr(
                item, key, default
            )
            due_date = getter("due_date")
            amount = _decimal_amount(getter("amount"), "amount")
            if due_date is None:
                errors.append(f"Installment {number} requires a due date.")
            elif previous_due_date is not None and due_date < previous_due_date:
                errors.append("Installment due dates must be in chronological order.")
            if due_date is not None:
                previous_due_date = due_date
            if amount <= MONEY_ZERO:
                errors.append(f"Installment {number} amount must be greater than zero.")

            installment = FeeInstallment(
                fee_account=account,
                installment_number=number,
                title=(getter("title", "") or "").strip(),
                due_date=due_date,
                amount=amount,
                notes=(getter("notes", "") or "").strip(),
            )
            installments.append(installment)
            total += amount

        if installments and total != account.final_fee:
            errors.append(
                f"Installments must total the final fee of {account.final_fee:.2f}."
            )
        if errors:
            raise ValidationError(errors)

        for installment in installments:
            installment.full_clean(validate_unique=False, validate_constraints=False)

        before = [
            _safe_installment_snapshot(installment)
            for installment in account.installments.order_by(
                "due_date", "installment_number", "id"
            )
        ]
        account.installments.all().delete()
        FeeInstallment.objects.bulk_create(installments)
        after = [
            _safe_installment_snapshot(installment)
            for installment in installments
        ]
        log_event(
            action="INSTALLMENT_PLAN_REPLACE",
            obj=account,
            user=actor,
            description=(
                f"Replaced installment plan for "
                f"{account.enrollment.enrollment_code}."
            ),
            before_data={"installments": before},
            after_data={"installments": after},
        )
        return tuple(installments)


def installment_states(
    fee_account,
    *,
    on_date=None,
    due_soon_days=DUE_SOON_DAYS,
    paid_total=None,
):
    on_date = on_date or timezone.localdate()
    horizon = on_date + timedelta(days=due_soon_days)
    if paid_total is None:
        paid_total = fee_account.get_paid_total()

    remaining_paid = paid_total
    states = []
    # FeeInstallment.Meta already supplies this ordering. Avoid chaining a new
    # order_by() here because it discards the related manager's prefetch cache
    # and otherwise creates one query per account on large result pages.
    installments = fee_account.installments.all()
    for installment in installments:
        allocated = min(max(remaining_paid, MONEY_ZERO), installment.amount)
        outstanding = installment.amount - allocated
        remaining_paid -= allocated

        if outstanding == MONEY_ZERO:
            collection_state = CollectionState.PAID
            due_state = DueState.SETTLED
        else:
            collection_state = (
                CollectionState.PARTIALLY_PAID
                if allocated > MONEY_ZERO
                else CollectionState.UNPAID
            )
            if installment.due_date < on_date:
                due_state = DueState.OVERDUE
            elif installment.due_date == on_date:
                due_state = DueState.DUE_TODAY
            elif installment.due_date <= horizon:
                due_state = DueState.DUE_SOON
            else:
                due_state = DueState.UPCOMING

        states.append(
            InstallmentState(
                installment=installment,
                allocated_amount=allocated,
                outstanding_amount=outstanding,
                collection_state=collection_state,
                due_state=due_state,
            )
        )
    return tuple(states)


def account_due_summary(
    fee_account,
    *,
    on_date=None,
    due_soon_days=DUE_SOON_DAYS,
    paid_total=None,
):
    states = installment_states(
        fee_account,
        on_date=on_date,
        due_soon_days=due_soon_days,
        paid_total=paid_total,
    )
    overdue = any(item.due_state == DueState.OVERDUE for item in states)
    due_today = any(item.due_state == DueState.DUE_TODAY for item in states)
    due_soon = any(item.due_state == DueState.DUE_SOON for item in states)
    if overdue:
        state = DueState.OVERDUE
    elif due_today:
        state = DueState.DUE_TODAY
    elif due_soon:
        state = DueState.DUE_SOON
    elif states and all(item.due_state == DueState.SETTLED for item in states):
        state = DueState.SETTLED
    elif states:
        state = DueState.UPCOMING
    else:
        state = DueState.NO_PLAN
    return AccountDueSummary(
        state=state,
        overdue=overdue,
        due_today=due_today,
        due_soon=due_soon,
        installments=states,
    )


def decorate_fee_accounts(
    accounts,
    *,
    on_date=None,
    due_soon_days=DUE_SOON_DAYS,
):
    accounts = list(accounts)
    for account in accounts:
        paid_total = account.get_paid_total()
        account.fee_status = account.get_fee_status()
        summary = account_due_summary(
            account,
            on_date=on_date,
            due_soon_days=due_soon_days,
            paid_total=paid_total,
        )
        account.due_summary = summary
        account.due_state = summary.state
        account.installment_states = summary.installments
    return accounts


def _sum_subquery(queryset):
    return (
        queryset.order_by()
        .values("fee_account")
        .annotate(total=Sum("amount"))
        .values("total")[:1]
    )


def filter_fee_accounts_by_due_state(
    queryset,
    state,
    *,
    on_date=None,
    due_soon_days=DUE_SOON_DAYS,
):
    """Filter accounts using cumulative FIFO obligations without join inflation."""

    on_date = on_date or timezone.localdate()
    horizon = on_date + timedelta(days=due_soon_days)
    payment_total = _sum_subquery(
        Payment.objects.filter(
            fee_account=OuterRef("pk"),
            status=Payment.Status.ACTIVE,
        )
    )
    before_total = _sum_subquery(
        FeeInstallment.objects.filter(
            fee_account=OuterRef("pk"),
            due_date__lt=on_date,
        )
    )
    today_total = _sum_subquery(
        FeeInstallment.objects.filter(
            fee_account=OuterRef("pk"),
            due_date=on_date,
        )
    )
    through_today_total = _sum_subquery(
        FeeInstallment.objects.filter(
            fee_account=OuterRef("pk"),
            due_date__lte=on_date,
        )
    )
    soon_total = _sum_subquery(
        FeeInstallment.objects.filter(
            fee_account=OuterRef("pk"),
            due_date__gt=on_date,
            due_date__lte=horizon,
        )
    )
    through_horizon_total = _sum_subquery(
        FeeInstallment.objects.filter(
            fee_account=OuterRef("pk"),
            due_date__lte=horizon,
        )
    )

    queryset = queryset.annotate(
        _due_paid=Coalesce(
            Subquery(payment_total, output_field=AGGREGATE_MONEY_FIELD),
            Value(MONEY_ZERO),
            output_field=AGGREGATE_MONEY_FIELD,
        ),
        _scheduled_before=Coalesce(
            Subquery(before_total, output_field=AGGREGATE_MONEY_FIELD),
            Value(MONEY_ZERO),
            output_field=AGGREGATE_MONEY_FIELD,
        ),
        _scheduled_today=Coalesce(
            Subquery(today_total, output_field=AGGREGATE_MONEY_FIELD),
            Value(MONEY_ZERO),
            output_field=AGGREGATE_MONEY_FIELD,
        ),
        _scheduled_through_today=Coalesce(
            Subquery(through_today_total, output_field=AGGREGATE_MONEY_FIELD),
            Value(MONEY_ZERO),
            output_field=AGGREGATE_MONEY_FIELD,
        ),
        _scheduled_soon=Coalesce(
            Subquery(soon_total, output_field=AGGREGATE_MONEY_FIELD),
            Value(MONEY_ZERO),
            output_field=AGGREGATE_MONEY_FIELD,
        ),
        _scheduled_through_horizon=Coalesce(
            Subquery(through_horizon_total, output_field=AGGREGATE_MONEY_FIELD),
            Value(MONEY_ZERO),
            output_field=AGGREGATE_MONEY_FIELD,
        ),
    )

    state = (state or "").strip().upper()
    if state == DueState.OVERDUE:
        return queryset.filter(_scheduled_before__gt=F("_due_paid"))
    if state == DueState.DUE_TODAY:
        return queryset.filter(
            _scheduled_today__gt=MONEY_ZERO,
            _scheduled_through_today__gt=F("_due_paid"),
        )
    if state == DueState.DUE_SOON:
        return queryset.filter(
            _scheduled_soon__gt=MONEY_ZERO,
            _scheduled_through_horizon__gt=F("_due_paid"),
        )
    return queryset
