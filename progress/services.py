from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from academics.models import CourseTopic
from audit.services import log_event, model_snapshot
from enrollments.models import Enrollment
from staff.models import Staff

from .models import EnrollmentTopicProgress


_UNSET = object()
PERCENT_QUANTUM = Decimal("0.01")
HOURS_QUANTUM = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class ProgressSummary:
    academic_percentage: Decimal | None
    attended_hours: Decimal
    training_hours_percentage: Decimal | None
    active_topic_count: int
    completed_topic_count: int


def active_course_topics(enrollment):
    enrollment_id = getattr(enrollment, "pk", enrollment)
    course_id = (
        enrollment.course_id
        if isinstance(enrollment, Enrollment)
        else Enrollment.objects.only("course_id").get(pk=enrollment_id).course_id
    )
    return CourseTopic.objects.filter(
        module__course_id=course_id,
        module__is_active=True,
        is_active=True,
    ).select_related("module")


@transaction.atomic
def ensure_enrollment_topic_progress(enrollment):
    """Lazily materialize default rows for every currently active course topic."""
    enrollment_id = getattr(enrollment, "pk", enrollment)
    enrollment = Enrollment.objects.select_for_update().get(pk=enrollment_id)
    topic_ids = list(active_course_topics(enrollment).values_list("pk", flat=True))
    existing = set(
        EnrollmentTopicProgress.objects.filter(
            enrollment=enrollment,
            topic_id__in=topic_ids,
        ).values_list("topic_id", flat=True)
    )
    EnrollmentTopicProgress.objects.bulk_create(
        [
            EnrollmentTopicProgress(enrollment=enrollment, topic_id=topic_id)
            for topic_id in topic_ids
            if topic_id not in existing
        ],
        ignore_conflicts=True,
    )
    return EnrollmentTopicProgress.objects.filter(
        enrollment=enrollment,
        topic_id__in=topic_ids,
    ).select_related("topic__module", "last_trainer")


@transaction.atomic
def update_topic_progress(
    enrollment,
    topic,
    *,
    status,
    actor=None,
    started_at=_UNSET,
    completed_at=_UNSET,
    trainer=_UNSET,
    notes=_UNSET,
):
    """Validate, update, and audit one enrollment/topic progress row."""
    enrollment_id = getattr(enrollment, "pk", enrollment)
    topic_id = getattr(topic, "pk", topic)
    try:
        enrollment = (
            Enrollment.objects.select_for_update()
            .select_related("course", "branch")
            .get(pk=enrollment_id)
        )
    except Enrollment.DoesNotExist as error:
        raise ValidationError({"enrollment": "Enrollment does not exist."}) from error
    try:
        topic = CourseTopic.objects.select_related("module__course").get(pk=topic_id)
    except CourseTopic.DoesNotExist as error:
        raise ValidationError({"topic": "Course topic does not exist."}) from error
    if topic.module.course_id != enrollment.course_id:
        raise ValidationError({"topic": "Topic must belong to the enrolled course."})
    if not topic.is_active or not topic.module.is_active:
        raise ValidationError({"topic": "Only active course topics can be updated."})
    if status not in EnrollmentTopicProgress.Status.values:
        raise ValidationError({"status": "Select a valid progress status."})

    progress, _created = EnrollmentTopicProgress.objects.select_for_update().get_or_create(
        enrollment=enrollment,
        topic=topic,
    )
    before = model_snapshot(progress)
    today = timezone.localdate()

    if status == EnrollmentTopicProgress.Status.NOT_STARTED:
        progress.started_at = None
        progress.completed_at = None
    elif status == EnrollmentTopicProgress.Status.IN_PROGRESS:
        progress.started_at = _date_value(started_at, progress.started_at, today)
        progress.completed_at = None
    elif status == EnrollmentTopicProgress.Status.COMPLETED:
        progress.started_at = _date_value(started_at, progress.started_at, today)
        progress.completed_at = _date_value(completed_at, progress.completed_at, today)
    else:
        progress.started_at = _date_value(started_at, progress.started_at, today)
        if completed_at is not _UNSET:
            progress.completed_at = completed_at

    if trainer is not _UNSET:
        if trainer in (None, ""):
            progress.last_trainer = None
        else:
            trainer_id = getattr(trainer, "pk", trainer)
            try:
                progress.last_trainer = Staff.objects.get(pk=trainer_id)
            except Staff.DoesNotExist as error:
                raise ValidationError(
                    {"last_trainer": "Trainer does not exist."}
                ) from error
    if notes is not _UNSET:
        progress.notes = notes or ""
    progress.status = status
    progress.full_clean()
    progress.save()
    log_event(
        action="PROGRESS_UPDATE",
        obj=progress,
        user=actor,
        description=(
            f"Updated {topic.title} progress for {enrollment.enrollment_code}."
        ),
        before_data=before,
        after_data=progress,
    )
    return progress


def _date_value(supplied, existing, default):
    if supplied is _UNSET or supplied is None:
        return existing or default
    return supplied


def academic_progress_percentage(enrollment):
    topic_ids = active_course_topics(enrollment).values_list("pk", flat=True)
    total = topic_ids.count()
    if total == 0:
        return None
    enrollment_id = getattr(enrollment, "pk", enrollment)
    completed = EnrollmentTopicProgress.objects.filter(
        enrollment_id=enrollment_id,
        topic_id__in=topic_ids,
        status=EnrollmentTopicProgress.Status.COMPLETED,
    ).count()
    return (Decimal(completed) * Decimal("100") / Decimal(total)).quantize(
        PERCENT_QUANTUM,
        rounding=ROUND_HALF_UP,
    )


def attended_training_hours(enrollment):
    """Sum only closed segments on Present/Late attendance records.

    Attendance models are resolved lazily so this app has no import-time or
    migration dependency on the concurrently developed attendance app.
    """
    AttendanceSegment = apps.get_model("attendance", "AttendanceSegment")
    AttendanceRecord = apps.get_model("attendance", "AttendanceRecord")
    enrollment_id = getattr(enrollment, "pk", enrollment)
    segments = AttendanceSegment.objects.filter(
        attendance_record__enrollment_id=enrollment_id,
        attendance_record__status__in=(
            AttendanceRecord.Status.PRESENT,
            AttendanceRecord.Status.LATE,
        ),
        check_out__isnull=False,
    ).values_list("check_in", "check_out")
    duration = sum((check_out - check_in for check_in, check_out in segments), timedelta())
    return (Decimal(str(duration.total_seconds())) / Decimal("3600")).quantize(
        HOURS_QUANTUM,
        rounding=ROUND_HALF_UP,
    )


def training_hours_percentage(enrollment):
    enrollment = (
        enrollment
        if isinstance(enrollment, Enrollment)
        else Enrollment.objects.select_related("course").get(pk=enrollment)
    )
    planned = enrollment.course.planned_training_hours
    if planned is None or planned <= 0:
        return None
    return (attended_training_hours(enrollment) * Decimal("100") / planned).quantize(
        PERCENT_QUANTUM,
        rounding=ROUND_HALF_UP,
    )


def progress_summary(enrollment):
    enrollment = (
        enrollment
        if isinstance(enrollment, Enrollment)
        else Enrollment.objects.select_related("course").get(pk=enrollment)
    )
    return progress_summaries((enrollment,))[enrollment.pk]


def progress_summaries(enrollments):
    """Calculate summaries for many enrollments with three grouped queries.

    This is intended for paginated directories and reports. Query cost remains
    constant as the number of rows on a page grows.
    """
    enrollments = list(enrollments)
    if not enrollments:
        return {}

    enrollment_ids = [item.pk for item in enrollments]
    course_ids = {item.course_id for item in enrollments}
    topic_counts = {
        row["module__course_id"]: row["total"]
        for row in CourseTopic.objects.filter(
            module__course_id__in=course_ids,
            module__is_active=True,
            is_active=True,
        )
        .values("module__course_id")
        .annotate(total=Count("id"))
    }
    completed_counts = {
        row["enrollment_id"]: row["total"]
        for row in EnrollmentTopicProgress.objects.filter(
            enrollment_id__in=enrollment_ids,
            status=EnrollmentTopicProgress.Status.COMPLETED,
            topic__is_active=True,
            topic__module__is_active=True,
        )
        .values("enrollment_id")
        .annotate(total=Count("id"))
    }

    AttendanceSegment = apps.get_model("attendance", "AttendanceSegment")
    AttendanceRecord = apps.get_model("attendance", "AttendanceRecord")
    durations = {enrollment_id: timedelta() for enrollment_id in enrollment_ids}
    for enrollment_id, check_in, check_out in AttendanceSegment.objects.filter(
        attendance_record__enrollment_id__in=enrollment_ids,
        attendance_record__status__in=(
            AttendanceRecord.Status.PRESENT,
            AttendanceRecord.Status.LATE,
        ),
        check_out__isnull=False,
    ).values_list("attendance_record__enrollment_id", "check_in", "check_out"):
        durations[enrollment_id] += check_out - check_in

    summaries = {}
    for enrollment in enrollments:
        total = topic_counts.get(enrollment.course_id, 0)
        completed = completed_counts.get(enrollment.pk, 0)
        academic_percentage = None
        if total:
            academic_percentage = (
                Decimal(completed) * Decimal("100") / Decimal(total)
            ).quantize(PERCENT_QUANTUM, rounding=ROUND_HALF_UP)
        attended_hours = (
            Decimal(str(durations[enrollment.pk].total_seconds())) / Decimal("3600")
        ).quantize(HOURS_QUANTUM, rounding=ROUND_HALF_UP)
        planned_hours = enrollment.course.planned_training_hours
        hours_percentage = None
        if planned_hours is not None and planned_hours > 0:
            hours_percentage = (
                attended_hours * Decimal("100") / planned_hours
            ).quantize(PERCENT_QUANTUM, rounding=ROUND_HALF_UP)
        summaries[enrollment.pk] = ProgressSummary(
            academic_percentage=academic_percentage,
            attended_hours=attended_hours,
            training_hours_percentage=hours_percentage,
            active_topic_count=total,
            completed_topic_count=completed,
        )
    return summaries
