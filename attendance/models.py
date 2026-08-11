from contextlib import contextmanager
from contextvars import ContextVar
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.urls import reverse
from django.utils import timezone

from academics.models import CourseTopic
from core.models import TimeStampedModel
from enrollments.models import Enrollment
from staff.models import Staff


class AttendanceHistoryImmutableError(RuntimeError):
    """Raised when application code bypasses an audited history workflow."""


class AttendanceRecordDeletionError(AttendanceHistoryImmutableError):
    """Backward-compatible error raised when attendance history is erased."""


_history_mutation_allowed = ContextVar(
    "attendance_history_mutation_allowed",
    default=False,
)


@contextmanager
def _allow_attendance_history_mutation():
    """Permit a narrowly-scoped update from an audited attendance service."""
    token = _history_mutation_allowed.set(True)
    try:
        yield
    finally:
        _history_mutation_allowed.reset(token)


def _guard_history_update(instance):
    if (
        instance.pk
        and not instance._state.adding
        and not _history_mutation_allowed.get()
    ):
        raise AttendanceHistoryImmutableError(
            "Attendance history can be changed only through an audited "
            "correction workflow."
        )


class AttendanceHistoryQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AttendanceHistoryImmutableError(
            "Attendance history cannot be bulk updated."
        )

    def delete(self):
        raise AttendanceRecordDeletionError(
            "Attendance history cannot be deleted; use an audited correction instead."
        )

    def bulk_update(self, objs, fields, batch_size=None):
        raise AttendanceHistoryImmutableError(
            "Attendance history cannot be bulk updated."
        )


class AttendanceRecordQuerySet(AttendanceHistoryQuerySet):
    pass


class AttendanceRecord(TimeStampedModel):
    class Status(models.TextChoices):
        PRESENT = "PRESENT", "Present"
        ABSENT = "ABSENT", "Absent"
        LATE = "LATE", "Late"
        LEAVE = "LEAVE", "Leave"
        CANCELLED = "CANCELLED", "Cancelled"
        HOLIDAY = "HOLIDAY", "Holiday"

    class Source(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        WALK_IN = "WALK_IN", "Walk-in"
        EXTRA = "EXTRA", "Extra session"
        RESCHEDULED = "RESCHEDULED", "Rescheduled"

    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.PROTECT,
        related_name="attendance_records",
    )
    date = models.DateField(db_index=True)
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PRESENT,
        db_index=True,
    )
    scheduled_start_snapshot = models.TimeField(null=True, blank=True)
    scheduled_end_snapshot = models.TimeField(null=True, blank=True)
    source = models.CharField(
        max_length=11,
        choices=Source.choices,
        default=Source.SCHEDULED,
        db_index=True,
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="attendance_records_created",
        null=True,
        blank=True,
    )

    objects = AttendanceRecordQuerySet.as_manager()

    class Meta:
        ordering = ("-date", "enrollment__enrollment_code")
        constraints = (
            models.UniqueConstraint(
                fields=("enrollment", "date"),
                name="att_record_enr_date_uniq",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        scheduled_start_snapshot__isnull=True,
                        scheduled_end_snapshot__isnull=True,
                    )
                    | Q(
                        scheduled_start_snapshot__isnull=False,
                        scheduled_end_snapshot__isnull=False,
                        scheduled_end_snapshot__gt=F("scheduled_start_snapshot"),
                    )
                ),
                name="att_record_snapshot_order",
            ),
        )
        indexes = (
            models.Index(fields=("date", "status"), name="att_date_status_idx"),
            models.Index(fields=("date", "source"), name="att_date_source_idx"),
        )

    def __str__(self):
        return (
            f"{self.enrollment.enrollment_code} - {self.date:%d-%m-%Y} "
            f"({self.get_status_display()})"
        )

    def get_absolute_url(self):
        return reverse("attendance:attendance_detail", kwargs={"pk": self.pk})

    @property
    def total_duration(self):
        return sum(
            (
                segment.check_out - segment.check_in
                for segment in self.segments.all()
                if segment.check_out is not None
            ),
            timedelta(),
        )

    @property
    def has_open_segment(self):
        return self.segments.filter(check_out__isnull=True).exists()

    def clean(self):
        super().clean()
        errors = {}
        has_start = self.scheduled_start_snapshot is not None
        has_end = self.scheduled_end_snapshot is not None
        if has_start != has_end:
            errors["scheduled_end_snapshot"] = (
                "Provide both scheduled snapshot times or leave both blank."
            )
        elif has_start and self.scheduled_end_snapshot <= self.scheduled_start_snapshot:
            errors["scheduled_end_snapshot"] = (
                "Scheduled end time must be later than scheduled start time."
            )
        if self.enrollment_id and self.date and self.date < self.enrollment.join_date:
            errors["date"] = "Attendance cannot be before the enrollment joining date."
        if (
            self.pk
            and self.status
            not in (self.Status.PRESENT, self.Status.LATE)
            and self.segments.exists()
        ):
            errors["status"] = (
                "A record with attendance segments must be Present or Late."
            )
        if errors:
            raise ValidationError(errors)
        self.notes = (self.notes or "").strip()

    def save(self, *args, **kwargs):
        _guard_history_update(self)
        self.notes = (self.notes or "").strip()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AttendanceRecordDeletionError(
            "Attendance records cannot be deleted; correct their status instead."
        )


class AttendanceSegment(TimeStampedModel):
    attendance_record = models.ForeignKey(
        AttendanceRecord,
        on_delete=models.PROTECT,
        related_name="segments",
    )
    check_in = models.DateTimeField()
    check_out = models.DateTimeField(null=True, blank=True)
    trainer = models.ForeignKey(
        Staff,
        on_delete=models.SET_NULL,
        related_name="attendance_segments",
        null=True,
        blank=True,
    )
    notes = models.TextField(blank=True)

    objects = AttendanceHistoryQuerySet.as_manager()

    class Meta:
        ordering = ("check_in", "id")
        constraints = (
            models.CheckConstraint(
                condition=Q(check_out__isnull=True) | Q(check_out__gt=F("check_in")),
                name="att_seg_checkout_after_in",
            ),
        )
        indexes = (
            models.Index(
                fields=("attendance_record", "check_in"),
                name="att_seg_record_checkin_idx",
            ),
        )

    def __str__(self):
        state = (
            timezone.localtime(self.check_out).strftime("%H:%M")
            if self.check_out
            else "open"
        )
        return (
            f"{self.attendance_record.enrollment.enrollment_code} - "
            f"{timezone.localtime(self.check_in):%d-%m-%Y %H:%M} to {state}"
        )

    @property
    def duration(self):
        if self.check_out is None:
            return None
        return self.check_out - self.check_in

    @property
    def is_open(self):
        return self.check_out is None

    def clean(self):
        super().clean()
        errors = {}
        if self.check_in and timezone.is_naive(self.check_in):
            errors["check_in"] = "Check-in must be timezone-aware."
        if self.check_out and timezone.is_naive(self.check_out):
            errors["check_out"] = "Check-out must be timezone-aware."
        if self.check_in and self.check_out and self.check_out <= self.check_in:
            errors["check_out"] = "Check-out must be later than check-in."
        if self.attendance_record_id and self.check_in and timezone.is_aware(
            self.check_in
        ):
            if timezone.localdate(self.check_in) != self.attendance_record.date:
                errors["check_in"] = (
                    "Check-in date must match the attendance record date."
                )
        if self.trainer_id and self.attendance_record_id:
            if (
                self.trainer.branch_id
                != self.attendance_record.enrollment.branch_id
            ):
                errors["trainer"] = (
                    "Trainer and enrollment must belong to the same branch."
                )

        if (
            self.attendance_record_id
            and self.check_in
            and timezone.is_aware(self.check_in)
        ):
            overlapping = AttendanceSegment.objects.filter(
                attendance_record_id=self.attendance_record_id
            ).exclude(pk=self.pk)
            if self.check_out is None:
                overlapping = overlapping.filter(
                    Q(check_out__isnull=True) | Q(check_out__gt=self.check_in)
                )
            else:
                overlapping = overlapping.filter(check_in__lt=self.check_out).filter(
                    Q(check_out__isnull=True) | Q(check_out__gt=self.check_in)
                )
            if overlapping.exists():
                errors["check_in"] = (
                    "Attendance segments for the same record cannot overlap."
                )
        if errors:
            raise ValidationError(errors)
        self.notes = (self.notes or "").strip()

    def save(self, *args, **kwargs):
        _guard_history_update(self)
        self.notes = (self.notes or "").strip()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AttendanceRecordDeletionError(
            "Attendance segments cannot be deleted; use an audited correction instead."
        )


class AttendanceTopic(TimeStampedModel):
    class CoverageStatus(models.TextChoices):
        COVERED = "COVERED", "Covered"
        PARTIAL = "PARTIAL", "Partially covered"
        PRACTICED = "PRACTICED", "Practiced"
        REVIEWED = "REVIEWED", "Reviewed"

    attendance_record = models.ForeignKey(
        AttendanceRecord,
        on_delete=models.PROTECT,
        related_name="topics_covered",
    )
    topic = models.ForeignKey(
        CourseTopic,
        on_delete=models.PROTECT,
        related_name="attendance_coverage",
    )
    coverage_status = models.CharField(
        max_length=10,
        choices=CoverageStatus.choices,
        default=CoverageStatus.COVERED,
    )
    notes = models.TextField(blank=True)

    objects = AttendanceHistoryQuerySet.as_manager()

    class Meta:
        ordering = (
            "topic__module__sequence",
            "topic__sequence",
            "id",
        )
        constraints = (
            models.UniqueConstraint(
                fields=("attendance_record", "topic"),
                name="att_topic_record_topic_uniq",
            ),
        )

    def __str__(self):
        return (
            f"{self.attendance_record.enrollment.enrollment_code} - "
            f"{self.topic.title} ({self.get_coverage_status_display()})"
        )

    def clean(self):
        super().clean()
        if self.attendance_record_id and self.topic_id:
            enrolled_course_id = self.attendance_record.enrollment.course_id
            if self.topic.module.course_id != enrolled_course_id:
                raise ValidationError(
                    {"topic": "Topic must belong to the enrollment's course."}
                )
        self.notes = (self.notes or "").strip()

    def save(self, *args, **kwargs):
        _guard_history_update(self)
        self.notes = (self.notes or "").strip()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AttendanceRecordDeletionError(
            "Attendance topic history cannot be deleted; correct it instead."
        )
