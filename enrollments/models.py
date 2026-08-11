import secrets
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import IntegrityError, models, router, transaction
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from academics.models import Course
from core.models import Branch, TimeStampedModel
from staff.models import Staff
from students.models import Student


CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_ATTEMPTS = 20


def generate_enrollment_code():
    year = timezone.localdate().year
    suffix = "".join(secrets.choice(CODE_ALPHABET) for _ in range(4))
    return f"ENR-{year}-{suffix}"


class Enrollment(TimeStampedModel):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        COMPLETED = "COMPLETED", "Completed"
        ON_HOLD = "ON_HOLD", "On hold"
        DISCONTINUED = "DISCONTINUED", "Discontinued"
        CANCELLED = "CANCELLED", "Cancelled"

    class CertificateStatus(models.TextChoices):
        NOT_REQUESTED = "NOT_REQUESTED", "Not requested"
        PENDING = "PENDING", "Pending"
        ISSUED = "ISSUED", "Issued"

    enrollment_code = models.CharField(
        max_length=20,
        unique=True,
        editable=False,
        blank=True,
    )
    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="enrollments",
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="enrollments",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="enrollments",
    )
    join_date = models.DateField(default=timezone.localdate)
    expected_completion_date = models.DateField(null=True, blank=True)
    completion_date = models.DateField(null=True, blank=True)
    primary_trainer = models.ForeignKey(
        Staff,
        on_delete=models.SET_NULL,
        related_name="primary_enrollments",
        null=True,
        blank=True,
    )
    status = models.CharField(
        max_length=14,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    agreed_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    final_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
    )
    certificate_status = models.CharField(
        max_length=14,
        choices=CertificateStatus.choices,
        default=CertificateStatus.NOT_REQUESTED,
    )
    certificate_number = models.CharField(
        max_length=100,
        unique=True,
        null=True,
        blank=True,
    )
    certificate_issue_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ("-join_date", "-id")
        indexes = (
            models.Index(fields=("branch", "status"), name="enr_branch_status_idx"),
            models.Index(fields=("student", "status"), name="enr_student_status_idx"),
            models.Index(fields=("course", "status"), name="enr_course_status_idx"),
        )
        constraints = (
            models.CheckConstraint(
                condition=Q(agreed_fee__gte=0),
                name="enr_agreed_fee_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(discount_amount__gte=0),
                name="enr_discount_nonneg",
            ),
            models.CheckConstraint(
                condition=Q(discount_amount__lte=F("agreed_fee")),
                name="enr_discount_lte_agreed",
            ),
            models.CheckConstraint(
                condition=Q(final_fee=F("agreed_fee") - F("discount_amount")),
                name="enr_final_fee_matches",
            ),
            models.CheckConstraint(
                condition=(
                    Q(expected_completion_date__isnull=True)
                    | Q(expected_completion_date__gte=F("join_date"))
                ),
                name="enr_expected_after_join",
            ),
            models.CheckConstraint(
                condition=(
                    Q(completion_date__isnull=True)
                    | Q(completion_date__gte=F("join_date"))
                ),
                name="enr_completed_after_join",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="COMPLETED", completion_date__isnull=False)
                    | (~Q(status="COMPLETED") & Q(completion_date__isnull=True))
                ),
                name="enr_completion_status_date",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        certificate_status="ISSUED",
                        certificate_number__isnull=False,
                        certificate_issue_date__isnull=False,
                        status="COMPLETED",
                    )
                    | (
                        ~Q(certificate_status="ISSUED")
                        & Q(certificate_number__isnull=True)
                        & Q(certificate_issue_date__isnull=True)
                    )
                ),
                name="enr_certificate_state",
            ),
        )

    def __str__(self):
        return f"{self.enrollment_code} - {self.student.full_name} / {self.course.name}"

    def get_absolute_url(self):
        return reverse("enrollments:enrollment_detail", kwargs={"pk": self.pk})

    def clean(self):
        super().clean()
        self._calculate_final_fee()
        self.certificate_number = self._normalise_certificate_number(
            self.certificate_number
        )
        errors = {}

        agreed_fee = self.agreed_fee if self.agreed_fee is not None else Decimal("0.00")
        discount_amount = (
            self.discount_amount
            if self.discount_amount is not None
            else Decimal("0.00")
        )
        if discount_amount > agreed_fee:
            errors["discount_amount"] = "Discount cannot exceed the agreed fee."
        if (
            self.expected_completion_date
            and self.join_date
            and self.expected_completion_date < self.join_date
        ):
            errors["expected_completion_date"] = (
                "Expected completion cannot be before the joining date."
            )
        if self.completion_date and self.join_date and self.completion_date < self.join_date:
            errors["completion_date"] = (
                "Completion date cannot be before the joining date."
            )
        if self.status == self.Status.COMPLETED and not self.completion_date:
            errors["completion_date"] = "A completed enrollment needs a completion date."
        if self.status != self.Status.COMPLETED and self.completion_date:
            errors["completion_date"] = (
                "Completion date is only valid for a completed enrollment."
            )
        if self.student_id and self.branch_id:
            if self.student.branch_id != self.branch_id:
                errors["student"] = "Student and enrollment must belong to the same branch."
        if self.primary_trainer_id and self.branch_id:
            if self.primary_trainer.branch_id != self.branch_id:
                errors["primary_trainer"] = (
                    "Primary trainer and enrollment must belong to the same branch."
                )

        if self.certificate_status == self.CertificateStatus.ISSUED:
            if self.status != self.Status.COMPLETED:
                errors["certificate_status"] = (
                    "A certificate can be issued only for a completed enrollment."
                )
            if not self.certificate_number:
                errors["certificate_number"] = (
                    "Certificate number is required when a certificate is issued."
                )
            if not self.certificate_issue_date:
                errors["certificate_issue_date"] = (
                    "Issue date is required when a certificate is issued."
                )
            elif self.completion_date and self.certificate_issue_date < self.completion_date:
                errors["certificate_issue_date"] = (
                    "Certificate issue date cannot be before course completion."
                )
        elif self.certificate_number or self.certificate_issue_date:
            errors["certificate_status"] = (
                "Certificate details can be entered only when status is Issued."
            )

        if errors:
            raise ValidationError(errors)

    @staticmethod
    def _normalise_certificate_number(value):
        value = (value or "").strip().upper()
        return value or None

    def _calculate_final_fee(self):
        agreed = self.agreed_fee if self.agreed_fee is not None else Decimal("0.00")
        discount = (
            self.discount_amount
            if self.discount_amount is not None
            else Decimal("0.00")
        )
        self.final_fee = agreed - discount

    def save(self, *args, **kwargs):
        self._calculate_final_fee()
        self.certificate_number = self._normalise_certificate_number(
            self.certificate_number
        )
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)

        update_fields = kwargs.get("update_fields")
        if update_fields and {"agreed_fee", "discount_amount"}.intersection(update_fields):
            kwargs["update_fields"] = tuple(set(update_fields) | {"final_fee"})
        if update_fields and "certificate_number" in update_fields:
            kwargs["update_fields"] = tuple(
                set(kwargs["update_fields"]) | {"certificate_number"}
            )

        if self.pk:
            original_code = (
                type(self)
                ._default_manager.using(using)
                .filter(pk=self.pk)
                .values_list("enrollment_code", flat=True)
                .first()
            )
            if original_code and self.enrollment_code != original_code:
                raise ValidationError(
                    {"enrollment_code": "A generated enrollment code cannot be changed."}
                )

        if self.enrollment_code:
            self.enrollment_code = self.enrollment_code.strip().upper()
            return super().save(*args, **kwargs)

        last_collision = None
        for _ in range(CODE_ATTEMPTS):
            self.enrollment_code = generate_enrollment_code()
            try:
                with transaction.atomic(using=using):
                    return super().save(*args, **kwargs)
            except IntegrityError as error:
                collision = (
                    type(self)
                    ._default_manager.using(using)
                    .filter(enrollment_code=self.enrollment_code)
                    .exists()
                )
                if not collision:
                    raise
                last_collision = error
                self.enrollment_code = ""

        raise RuntimeError(
            "Could not allocate a unique enrollment code after repeated attempts."
        ) from last_collision


class StudentSchedule(TimeStampedModel):
    class Weekday(models.IntegerChoices):
        MONDAY = 0, "Monday"
        TUESDAY = 1, "Tuesday"
        WEDNESDAY = 2, "Wednesday"
        THURSDAY = 3, "Thursday"
        FRIDAY = 4, "Friday"
        SATURDAY = 5, "Saturday"
        SUNDAY = 6, "Sunday"

    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.PROTECT,
        related_name="schedules",
    )
    day_of_week = models.PositiveSmallIntegerField(
        choices=Weekday.choices,
        validators=[MinValueValidator(0), MaxValueValidator(6)],
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    effective_from = models.DateField(default=timezone.localdate)
    effective_until = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ("day_of_week", "start_time", "id")
        indexes = (
            models.Index(
                fields=("is_active", "day_of_week", "effective_from"),
                name="enr_sched_active_day_idx",
            ),
        )
        constraints = (
            models.CheckConstraint(
                condition=Q(day_of_week__gte=0, day_of_week__lte=6),
                name="enr_schedule_valid_weekday",
            ),
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")),
                name="enr_schedule_time_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(effective_until__isnull=True)
                    | Q(effective_until__gte=F("effective_from"))
                ),
                name="enr_schedule_date_order",
            ),
            models.UniqueConstraint(
                fields=(
                    "enrollment",
                    "day_of_week",
                    "start_time",
                    "effective_from",
                ),
                name="enr_schedule_start_unique",
            ),
        )

    def __str__(self):
        return (
            f"{self.enrollment.enrollment_code} - {self.get_day_of_week_display()} "
            f"{self.start_time:%H:%M}-{self.end_time:%H:%M}"
        )

    def clean(self):
        super().clean()
        errors = {}
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            errors["end_time"] = "End time must be later than start time."
        if (
            self.effective_from
            and self.effective_until
            and self.effective_until < self.effective_from
        ):
            errors["effective_until"] = (
                "Effective-until date cannot be before effective-from date."
            )
        if errors:
            raise ValidationError(errors)

    def get_absolute_url(self):
        return self.enrollment.get_absolute_url()


class ScheduleTemplate(TimeStampedModel):
    name = models.CharField(max_length=150, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        self.name = " ".join((self.name or "").split())
        if not self.name:
            raise ValidationError({"name": "Template name cannot be blank."})

    def save(self, *args, **kwargs):
        self.name = " ".join((self.name or "").split())
        return super().save(*args, **kwargs)


class ScheduleTemplateRow(TimeStampedModel):
    template = models.ForeignKey(
        ScheduleTemplate,
        on_delete=models.PROTECT,
        related_name="rows",
    )
    day_of_week = models.PositiveSmallIntegerField(
        choices=StudentSchedule.Weekday.choices,
        validators=[MinValueValidator(0), MaxValueValidator(6)],
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    sequence = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ("sequence", "day_of_week", "start_time", "id")
        constraints = (
            models.CheckConstraint(
                condition=Q(day_of_week__gte=0, day_of_week__lte=6),
                name="enr_tplrow_valid_weekday",
            ),
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")),
                name="enr_tplrow_time_order",
            ),
            models.CheckConstraint(
                condition=Q(sequence__gte=1),
                name="enr_tplrow_sequence_pos",
            ),
            models.UniqueConstraint(
                fields=("template", "day_of_week", "start_time"),
                name="enr_tplrow_start_unique",
            ),
        )

    def __str__(self):
        return (
            f"{self.template.name} - {self.get_day_of_week_display()} "
            f"{self.start_time:%H:%M}-{self.end_time:%H:%M}"
        )

    def clean(self):
        super().clean()
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError(
                {"end_time": "End time must be later than start time."}
            )


class ScheduleException(TimeStampedModel):
    class ExceptionType(models.TextChoices):
        RESCHEDULED = "RESCHEDULED", "Rescheduled"
        CANCELLED = "CANCELLED", "Cancelled"
        EXTRA = "EXTRA", "Extra session"

    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.PROTECT,
        related_name="schedule_exceptions",
    )
    source_schedule = models.ForeignKey(
        StudentSchedule,
        on_delete=models.PROTECT,
        related_name="schedule_exceptions",
        null=True,
        blank=True,
        help_text="Recurring schedule occurrence being cancelled or rescheduled.",
    )
    original_date = models.DateField(null=True, blank=True)
    target_date = models.DateField(null=True, blank=True)
    exception_type = models.CharField(max_length=12, choices=ExceptionType.choices)
    new_start_time = models.TimeField(null=True, blank=True)
    new_end_time = models.TimeField(null=True, blank=True)
    reason = models.TextField()
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_schedule_exceptions",
    )

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = (
            models.Index(
                fields=("is_active", "original_date"),
                name="enr_exc_active_orig_idx",
            ),
            models.Index(
                fields=("is_active", "target_date"),
                name="enr_exc_active_tgt_idx",
            ),
        )
        constraints = (
            models.UniqueConstraint(
                fields=("source_schedule", "original_date"),
                name="enr_exception_source_date_uniq",
            ),
            models.UniqueConstraint(
                fields=(
                    "enrollment",
                    "exception_type",
                    "target_date",
                    "new_start_time",
                    "new_end_time",
                ),
                name="enr_exception_target_time_uniq",
            ),
            models.CheckConstraint(
                condition=(
                    Q(new_start_time__isnull=True, new_end_time__isnull=True)
                    | Q(new_start_time__isnull=False, new_end_time__isnull=False)
                ),
                name="enr_exception_time_pair",
            ),
            models.CheckConstraint(
                condition=(
                    Q(new_start_time__isnull=True)
                    | Q(new_end_time__gt=F("new_start_time"))
                ),
                name="enr_exception_time_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        exception_type="CANCELLED",
                        source_schedule__isnull=False,
                        original_date__isnull=False,
                        target_date__isnull=True,
                        new_start_time__isnull=True,
                        new_end_time__isnull=True,
                    )
                    | Q(
                        exception_type="RESCHEDULED",
                        source_schedule__isnull=False,
                        original_date__isnull=False,
                        target_date__isnull=False,
                        new_start_time__isnull=False,
                        new_end_time__isnull=False,
                    )
                    | Q(
                        exception_type="EXTRA",
                        source_schedule__isnull=True,
                        original_date__isnull=True,
                        target_date__isnull=False,
                        new_start_time__isnull=False,
                        new_end_time__isnull=False,
                    )
                ),
                name="enr_exception_valid_shape",
            ),
        )

    def __str__(self):
        session_date = self.target_date or self.original_date
        return (
            f"{self.enrollment.enrollment_code} - "
            f"{self.get_exception_type_display()} on {session_date:%d-%m-%Y}"
        )

    def clean(self):
        super().clean()
        errors = {}
        if not (self.reason or "").strip():
            errors["reason"] = "A reason is required."

        has_start = self.new_start_time is not None
        has_end = self.new_end_time is not None
        if has_start != has_end:
            errors["new_end_time"] = "Provide both the new start and end time."
        elif has_start and self.new_end_time <= self.new_start_time:
            errors["new_end_time"] = "End time must be later than start time."

        if self.exception_type == self.ExceptionType.CANCELLED:
            if not self.source_schedule_id:
                errors["source_schedule"] = (
                    "Source schedule is required for cancellation."
                )
            if not self.original_date:
                errors["original_date"] = "Original date is required for cancellation."
            if self.target_date:
                errors["target_date"] = "A cancelled session cannot have a target date."
            if has_start or has_end:
                errors["new_start_time"] = "A cancelled session cannot have new times."
        elif self.exception_type == self.ExceptionType.RESCHEDULED:
            if not self.source_schedule_id:
                errors["source_schedule"] = (
                    "Source schedule is required for rescheduling."
                )
            if not self.original_date:
                errors["original_date"] = "Original date is required for rescheduling."
            if not self.target_date:
                errors["target_date"] = "Target date is required for rescheduling."
            if not (has_start and has_end):
                errors["new_start_time"] = "New times are required for rescheduling."
        elif self.exception_type == self.ExceptionType.EXTRA:
            if self.source_schedule_id:
                errors["source_schedule"] = "An extra session has no source schedule."
            if self.original_date:
                errors["original_date"] = "An extra session has no original date."
            if not self.target_date:
                errors["target_date"] = "Target date is required for an extra session."
            if not (has_start and has_end):
                errors["new_start_time"] = "New times are required for an extra session."

        if self.source_schedule_id and self.enrollment_id:
            if self.source_schedule.enrollment_id != self.enrollment_id:
                errors["source_schedule"] = (
                    "Source schedule must belong to this enrollment."
                )
            elif self.original_date:
                if self.original_date.weekday() != self.source_schedule.day_of_week:
                    errors["original_date"] = (
                        "Original date must match the source schedule weekday."
                    )
                elif self.original_date < self.source_schedule.effective_from:
                    errors["original_date"] = (
                        "Original date is before the source schedule becomes effective."
                    )
                elif (
                    self.source_schedule.effective_until
                    and self.original_date > self.source_schedule.effective_until
                ):
                    errors["original_date"] = (
                        "Original date is after the source schedule ends."
                    )

        for field_name, value in (
            ("original_date", self.original_date),
            ("target_date", self.target_date),
        ):
            if value and self.enrollment_id and value < self.enrollment.join_date:
                errors[field_name] = "Session date cannot be before enrollment joining date."

        if errors:
            raise ValidationError(errors)
        self.reason = self.reason.strip()

    def save(self, *args, **kwargs):
        self.reason = (self.reason or "").strip()
        return super().save(*args, **kwargs)

    def get_absolute_url(self):
        return self.enrollment.get_absolute_url()
