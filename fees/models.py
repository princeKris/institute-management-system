import secrets
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import IntegrityError, models, router, transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from core.models import TimeStampedModel
from enrollments.models import Enrollment


MONEY_ZERO = Decimal("0.00")
MONEY_FIELD = DecimalField(max_digits=14, decimal_places=2)
RECEIPT_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
RECEIPT_ATTEMPTS = 20


class FinancialRecordImmutableError(RuntimeError):
    """Raised when application code attempts to rewrite issued finance data."""


def generate_receipt_number():
    year = timezone.localdate().year
    suffix = "".join(secrets.choice(RECEIPT_ALPHABET) for _ in range(8))
    return f"RCP-{year}-{suffix}"


class FeeAccountQuerySet(models.QuerySet):
    def with_totals(self):
        queryset = self.annotate(
            paid_total=Coalesce(
                Sum(
                    "payments__amount",
                    filter=Q(payments__status=Payment.Status.ACTIVE),
                ),
                Value(MONEY_ZERO),
                output_field=MONEY_FIELD,
            )
        )
        return queryset.annotate(
            balance=ExpressionWrapper(
                F("final_fee") - F("paid_total"),
                output_field=MONEY_FIELD,
            )
        )

    def paid(self):
        return self.with_totals().filter(balance=MONEY_ZERO)

    def partially_paid(self):
        return self.with_totals().filter(
            paid_total__gt=MONEY_ZERO,
            balance__gt=MONEY_ZERO,
        )

    def unpaid(self):
        return self.with_totals().filter(
            paid_total=MONEY_ZERO,
            final_fee__gt=MONEY_ZERO,
        )

    def outstanding(self):
        return self.with_totals().filter(balance__gt=MONEY_ZERO)


class FeeAccount(TimeStampedModel):
    enrollment = models.OneToOneField(
        Enrollment,
        on_delete=models.PROTECT,
        related_name="fee_account",
    )
    agreed_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(MONEY_ZERO)],
        editable=False,
    )
    discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=MONEY_ZERO,
        validators=[MinValueValidator(MONEY_ZERO)],
        editable=False,
    )
    final_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        editable=False,
    )

    objects = FeeAccountQuerySet.as_manager()

    class Meta:
        ordering = ("-enrollment__join_date", "-id")
        constraints = (
            models.CheckConstraint(
                condition=Q(agreed_fee__gte=0),
                name="fee_acct_agreed_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(discount_amount__gte=0),
                name="fee_acct_discount_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(discount_amount__lte=F("agreed_fee")),
                name="fee_acct_discount_lte_fee",
            ),
            models.CheckConstraint(
                condition=Q(final_fee=F("agreed_fee") - F("discount_amount")),
                name="fee_acct_final_matches",
            ),
        )
        permissions = (
            ("view_fee_reports", "Can view fee reports"),
        )

    def __str__(self):
        return f"Fees for {self.enrollment.enrollment_code}"

    def get_absolute_url(self):
        return reverse("fees:account_detail", kwargs={"pk": self.pk})

    def clean(self):
        super().clean()
        agreed = self.agreed_fee if self.agreed_fee is not None else MONEY_ZERO
        discount = (
            self.discount_amount
            if self.discount_amount is not None
            else MONEY_ZERO
        )
        self.final_fee = agreed - discount
        if discount > agreed:
            raise ValidationError(
                {"discount_amount": "Discount cannot exceed the agreed fee."}
            )

    def save(self, *args, **kwargs):
        agreed = self.agreed_fee if self.agreed_fee is not None else MONEY_ZERO
        discount = (
            self.discount_amount
            if self.discount_amount is not None
            else MONEY_ZERO
        )
        self.final_fee = agreed - discount
        update_fields = kwargs.get("update_fields")
        if update_fields and {"agreed_fee", "discount_amount"}.intersection(
            update_fields
        ):
            kwargs["update_fields"] = tuple(set(update_fields) | {"final_fee"})
        return super().save(*args, **kwargs)

    def get_paid_total(self):
        if "paid_total" in self.__dict__:
            return self.__dict__["paid_total"]
        return (
            self.payments.filter(status=Payment.Status.ACTIVE).aggregate(
                total=Coalesce(
                    Sum("amount"),
                    Value(MONEY_ZERO),
                    output_field=MONEY_FIELD,
                )
            )["total"]
        )

    def get_balance(self):
        if "balance" in self.__dict__:
            return self.__dict__["balance"]
        return self.final_fee - self.get_paid_total()

    def get_fee_status(self):
        paid_total = self.get_paid_total()
        balance = self.final_fee - paid_total
        if balance == MONEY_ZERO:
            return "PAID"
        if paid_total > MONEY_ZERO:
            return "PARTIALLY_PAID"
        return "UNPAID"


class FeeInstallment(TimeStampedModel):
    fee_account = models.ForeignKey(
        FeeAccount,
        on_delete=models.PROTECT,
        related_name="installments",
    )
    installment_number = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=120, blank=True)
    due_date = models.DateField(db_index=True)
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ("due_date", "installment_number", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("fee_account", "installment_number"),
                name="fee_inst_account_number_uniq",
            ),
            models.CheckConstraint(
                condition=Q(installment_number__gt=0),
                name="fee_inst_number_positive",
            ),
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="fee_inst_amount_positive",
            ),
        )
        indexes = (
            models.Index(
                fields=("fee_account", "due_date"),
                name="fee_inst_account_due_idx",
            ),
        )

    def __str__(self):
        title = self.title or f"Installment {self.installment_number}"
        return f"{self.fee_account.enrollment.enrollment_code} - {title}"

    def clean(self):
        super().clean()
        self.title = (self.title or "").strip()
        self.notes = (self.notes or "").strip()
        errors = {}
        if self.installment_number is not None and self.installment_number <= 0:
            errors["installment_number"] = "Installment number must be positive."
        if self.amount is not None and self.amount <= MONEY_ZERO:
            errors["amount"] = "Installment amount must be greater than zero."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.title = (self.title or "").strip()
        self.notes = (self.notes or "").strip()
        return super().save(*args, **kwargs)


class ImmutablePaymentQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise FinancialRecordImmutableError(
            "Issued payments cannot be updated through a queryset."
        )

    def delete(self):
        raise FinancialRecordImmutableError("Issued payments cannot be deleted.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise FinancialRecordImmutableError("Issued payments cannot be updated.")


class PaymentManager(models.Manager.from_queryset(ImmutablePaymentQuerySet)):
    use_in_migrations = True


class Payment(models.Model):
    class Mode(models.TextChoices):
        CASH = "CASH", "Cash"
        UPI = "UPI", "UPI"
        BANK_TRANSFER = "BANK_TRANSFER", "Bank transfer"
        CARD = "CARD", "Card"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        VOID = "VOID", "Void"

    fee_account = models.ForeignKey(
        FeeAccount,
        on_delete=models.PROTECT,
        related_name="payments",
    )
    receipt_number = models.CharField(
        max_length=24,
        unique=True,
        editable=False,
        blank=True,
    )
    payment_date = models.DateField(default=timezone.localdate, db_index=True)
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    payment_mode = models.CharField(max_length=20, choices=Mode.choices)
    reference_number = models.CharField(max_length=100, blank=True, db_index=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="received_fee_payments",
    )
    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
        editable=False,
    )
    void_reason = models.TextField(blank=True, editable=False)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="voided_fee_payments",
        null=True,
        blank=True,
        editable=False,
    )
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = PaymentManager()

    class Meta:
        ordering = ("-payment_date", "-created_at", "-id")
        constraints = (
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="fee_pay_amount_positive",
            ),
            models.CheckConstraint(
                condition=Q(
                    payment_mode__in=("CASH", "UPI", "BANK_TRANSFER", "CARD", "OTHER")
                ),
                name="fee_pay_valid_mode",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("ACTIVE", "VOID")),
                name="fee_pay_valid_status",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="ACTIVE",
                        void_reason="",
                        voided_by__isnull=True,
                        voided_at__isnull=True,
                    )
                    | (
                        Q(
                            status="VOID",
                            voided_by__isnull=False,
                            voided_at__isnull=False,
                        )
                        & ~Q(void_reason="")
                    )
                ),
                name="fee_pay_void_state",
            ),
            models.CheckConstraint(
                condition=(
                    Q(payment_mode__in=("CASH", "OTHER"))
                    | ~Q(reference_number="")
                ),
                name="fee_pay_electronic_ref",
            ),
        )
        indexes = (
            models.Index(
                fields=("fee_account", "status"),
                name="fee_pay_account_status_idx",
            ),
            models.Index(
                fields=("status", "payment_date"),
                name="fee_pay_status_date_idx",
            ),
            models.Index(
                fields=("payment_mode", "payment_date"),
                name="fee_pay_mode_date_idx",
            ),
        )
        permissions = (
            ("void_payment", "Can void payments"),
        )

    def __str__(self):
        return f"{self.receipt_number} - {self.amount}"

    def get_absolute_url(self):
        return reverse("fees:payment_receipt", kwargs={"pk": self.pk})

    def clean(self):
        super().clean()
        self.receipt_number = (self.receipt_number or "").strip().upper()
        self.reference_number = (self.reference_number or "").strip()
        self.notes = (self.notes or "").strip()
        self.void_reason = (self.void_reason or "").strip()
        errors = {}

        if self.amount is not None and self.amount <= MONEY_ZERO:
            errors["amount"] = "Payment amount must be greater than zero."
        if self.payment_date and self.payment_date > timezone.localdate():
            errors["payment_date"] = "Payment date cannot be in the future."
        if (
            self.payment_mode
            in (self.Mode.UPI, self.Mode.BANK_TRANSFER, self.Mode.CARD)
            and not self.reference_number
        ):
            errors["reference_number"] = (
                "A reference number is required for electronic payments."
            )

        if self.status == self.Status.ACTIVE:
            if self.void_reason or self.voided_by_id or self.voided_at:
                errors["status"] = "An active payment cannot contain void details."
        elif self.status == self.Status.VOID:
            if not self.void_reason:
                errors["void_reason"] = "A reason is required to void a payment."
            if not self.voided_by_id:
                errors["voided_by"] = "The user voiding the payment is required."
            if not self.voided_at:
                errors["voided_at"] = "The void timestamp is required."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.receipt_number = (self.receipt_number or "").strip().upper()
        self.reference_number = (self.reference_number or "").strip()
        self.notes = (self.notes or "").strip()
        self.void_reason = (self.void_reason or "").strip()
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)

        if self.pk:
            original = (
                type(self)
                .objects.using(using)
                .filter(pk=self.pk)
                .values(
                    "fee_account_id",
                    "receipt_number",
                    "payment_date",
                    "amount",
                    "payment_mode",
                    "reference_number",
                    "received_by_id",
                    "notes",
                    "status",
                    "created_at",
                )
                .first()
            )
            if original is None:
                raise ValidationError("The payment no longer exists.")
            immutable_fields = (
                "fee_account_id",
                "receipt_number",
                "payment_date",
                "amount",
                "payment_mode",
                "reference_number",
                "received_by_id",
                "notes",
                "created_at",
            )
            changed = [
                field
                for field in immutable_fields
                if getattr(self, field) != original[field]
            ]
            if changed:
                raise FinancialRecordImmutableError(
                    "Issued payment details cannot be changed; void and reissue it."
                )
            if original["status"] == self.Status.VOID:
                raise FinancialRecordImmutableError(
                    "A void payment cannot be changed or restored."
                )
            if self.status != self.Status.VOID:
                raise FinancialRecordImmutableError(
                    "The only permitted payment update is ACTIVE to VOID."
                )
            return super().save(*args, **kwargs)

        if self.receipt_number:
            return super().save(*args, **kwargs)

        last_collision = None
        for _ in range(RECEIPT_ATTEMPTS):
            self.receipt_number = generate_receipt_number()
            try:
                with transaction.atomic(using=using):
                    return super().save(*args, **kwargs)
            except IntegrityError as error:
                collision = (
                    type(self)
                    .objects.using(using)
                    .filter(receipt_number=self.receipt_number)
                    .exists()
                )
                if not collision:
                    raise
                last_collision = error
                self.receipt_number = ""

        raise RuntimeError(
            "Could not allocate a unique receipt number after repeated attempts."
        ) from last_collision

    def delete(self, *args, **kwargs):
        raise FinancialRecordImmutableError("Issued payments cannot be deleted.")
