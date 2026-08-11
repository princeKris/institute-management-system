from dataclasses import dataclass
from datetime import date as date_type, datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from academics.models import CourseTopic
from audit.services import log_event
from enrollments.models import Enrollment
from enrollments.services import expected_sessions_for_date
from staff.models import Staff

from .models import (
    AttendanceRecord,
    AttendanceSegment,
    AttendanceTopic,
    _allow_attendance_history_mutation,
)


_UNSET = object()


@dataclass(frozen=True, slots=True)
class ExpectedAttendanceSnapshot:
    start_time: object
    end_time: object
    source: str


def _validate_aware(value, field_name):
    if not isinstance(value, datetime):
        raise ValidationError({field_name: "Enter a valid date and time."})
    if timezone.is_naive(value):
        raise ValidationError({field_name: "Date and time must be timezone-aware."})


def _validate_date(value):
    if not isinstance(value, date_type) or isinstance(value, datetime):
        raise ValidationError({"date": "Enter a valid attendance date."})


def _record_snapshot(record):
    return {
        "enrollment_id": record.enrollment_id,
        "date": record.date,
        "status": record.status,
        "scheduled_start_snapshot": record.scheduled_start_snapshot,
        "scheduled_end_snapshot": record.scheduled_end_snapshot,
        "source": record.source,
        "notes": record.notes,
        "created_by_id": record.created_by_id,
    }


def _segment_snapshot(segment):
    return {
        "attendance_record_id": segment.attendance_record_id,
        "check_in": segment.check_in,
        "check_out": segment.check_out,
        "trainer_id": segment.trainer_id,
        "notes": segment.notes,
    }


def _topic_snapshot(attendance_topic):
    return {
        "attendance_record_id": attendance_topic.attendance_record_id,
        "topic_id": attendance_topic.topic_id,
        "coverage_status": attendance_topic.coverage_status,
        "notes": attendance_topic.notes,
    }


def _expected_snapshot(enrollment, on_date):
    sessions = [
        session
        for session in expected_sessions_for_date(
            on_date,
            branch=enrollment.branch_id,
            enrollment=enrollment.pk,
        )
    ]
    if not sessions:
        return None

    start_time = min(session.start_time for session in sessions)
    end_time = max(session.end_time for session in sessions)
    sources = {session.source for session in sessions}
    if len(sources) == 1:
        source = sources.pop()
    elif AttendanceRecord.Source.SCHEDULED in sources:
        source = AttendanceRecord.Source.SCHEDULED
    elif AttendanceRecord.Source.RESCHEDULED in sources:
        source = AttendanceRecord.Source.RESCHEDULED
    else:
        source = AttendanceRecord.Source.EXTRA
    return ExpectedAttendanceSnapshot(start_time, end_time, source)


def _record_defaults(enrollment, on_date, actor, *, status, notes=""):
    expected = _expected_snapshot(enrollment, on_date)
    if expected is None:
        source = AttendanceRecord.Source.WALK_IN
        start_time = None
        end_time = None
    else:
        source = expected.source
        start_time = expected.start_time
        end_time = expected.end_time
    return {
        "status": status,
        "scheduled_start_snapshot": start_time,
        "scheduled_end_snapshot": end_time,
        "source": source,
        "notes": (notes or "").strip(),
        "created_by": actor if getattr(actor, "is_authenticated", False) else None,
    }


def _get_locked_enrollment(enrollment):
    enrollment_id = getattr(enrollment, "pk", enrollment)
    try:
        return (
            Enrollment.objects.select_for_update()
            .select_related("student", "course", "branch", "primary_trainer")
            .get(pk=enrollment_id)
        )
    except Enrollment.DoesNotExist as error:
        raise ValidationError({"enrollment": "Enrollment does not exist."}) from error


def _get_locked_record(record):
    record_id = getattr(record, "pk", record)
    try:
        return (
            AttendanceRecord.objects.select_for_update()
            .select_related(
                "enrollment__student",
                "enrollment__course",
                "enrollment__branch",
                "created_by",
            )
            .get(pk=record_id)
        )
    except AttendanceRecord.DoesNotExist as error:
        raise ValidationError(
            {"attendance_record": "Attendance record does not exist."}
        ) from error


def _validate_active_enrollment(enrollment):
    if enrollment.status != Enrollment.Status.ACTIVE:
        raise ValidationError(
            {"enrollment": "Attendance can be recorded only for an active enrollment."}
        )


@transaction.atomic
def check_in(
    enrollment,
    *,
    actor=None,
    at=None,
    trainer=None,
    notes="",
    status=None,
    source=None,
):
    """Open a non-overlapping attendance segment, creating its daily record."""
    at = at or timezone.now()
    _validate_aware(at, "check_in")
    enrollment = _get_locked_enrollment(enrollment)
    _validate_active_enrollment(enrollment)
    on_date = timezone.localdate(at)

    initial_status = status or AttendanceRecord.Status.PRESENT
    if initial_status not in (
        AttendanceRecord.Status.PRESENT,
        AttendanceRecord.Status.LATE,
    ):
        raise ValidationError(
            {"status": "Check-in status must be Present or Late."}
        )

    defaults = _record_defaults(
        enrollment,
        on_date,
        actor,
        status=initial_status,
    )
    if source and source not in AttendanceRecord.Source.values:
        raise ValidationError({"source": "Select a valid attendance source."})
    if source and source != defaults["source"]:
        raise ValidationError(
            {"source": "Attendance source does not match the effective schedule."}
        )

    record, created = AttendanceRecord.objects.select_for_update().get_or_create(
        enrollment=enrollment,
        date=on_date,
        defaults=defaults,
    )
    if created:
        record.full_clean()
        with _allow_attendance_history_mutation():
            record.save()
        log_event(
            action="ATTENDANCE_CREATE",
            obj=record,
            user=actor,
            description=(
                f"Created attendance record for {enrollment.enrollment_code} "
                f"on {on_date:%d-%m-%Y}."
            ),
            after_data=_record_snapshot(record),
        )
    elif record.status not in (
        AttendanceRecord.Status.PRESENT,
        AttendanceRecord.Status.LATE,
    ) or (status == AttendanceRecord.Status.LATE and record.status != status):
        before = _record_snapshot(record)
        record.status = initial_status
        record.full_clean()
        with _allow_attendance_history_mutation():
            record.save(update_fields=("status", "updated_at"))
        log_event(
            action="ATTENDANCE_STATUS_CORRECTION",
            obj=record,
            user=actor,
            description=(
                f"Changed attendance status during check-in for "
                f"{enrollment.enrollment_code}."
            ),
            before_data=before,
            after_data=_record_snapshot(record),
        )

    existing_segments = list(
        AttendanceSegment.objects.select_for_update().filter(
            attendance_record=record
        )
    )
    if any(segment.check_out is None for segment in existing_segments):
        raise ValidationError(
            {"check_in": "This attendance record already has an open segment."}
        )

    trainer_id = getattr(trainer, "pk", trainer)
    trainer_instance = None
    if trainer_id:
        try:
            trainer_instance = Staff.objects.get(pk=trainer_id)
        except Staff.DoesNotExist as error:
            raise ValidationError({"trainer": "Trainer does not exist."}) from error

    segment = AttendanceSegment(
        attendance_record=record,
        check_in=at,
        trainer=trainer_instance,
        notes=(notes or "").strip(),
    )
    segment.full_clean()
    segment.save()
    log_event(
        action="ATTENDANCE_CHECK_IN",
        obj=segment,
        user=actor,
        description=(
            f"Checked in {enrollment.student.full_name} for "
            f"{enrollment.enrollment_code}."
        ),
        after_data=_segment_snapshot(segment),
    )
    return segment


@transaction.atomic
def check_out(segment, *, actor=None, at=None, notes=None):
    """Close one open attendance segment."""
    at = at or timezone.now()
    _validate_aware(at, "check_out")
    segment_id = getattr(segment, "pk", segment)
    try:
        segment = (
            AttendanceSegment.objects.select_for_update()
            .select_related(
                "attendance_record__enrollment__student",
                "attendance_record__enrollment__course",
                "attendance_record__enrollment__branch",
                "trainer",
            )
            .get(pk=segment_id)
        )
    except AttendanceSegment.DoesNotExist as error:
        raise ValidationError(
            {"attendance_segment": "Attendance segment does not exist."}
        ) from error

    AttendanceRecord.objects.select_for_update().get(
        pk=segment.attendance_record_id
    )
    if segment.check_out is not None:
        raise ValidationError({"check_out": "This segment is already checked out."})
    if at <= segment.check_in:
        raise ValidationError(
            {"check_out": "Check-out must be later than check-in."}
        )

    before = _segment_snapshot(segment)
    segment.check_out = at
    if notes is not None:
        segment.notes = (notes or "").strip()
    segment.full_clean()
    fields = ["check_out", "updated_at"]
    if notes is not None:
        fields.append("notes")
    with _allow_attendance_history_mutation():
        segment.save(update_fields=fields)
    log_event(
        action="ATTENDANCE_CHECK_OUT",
        obj=segment,
        user=actor,
        description=(
            f"Checked out {segment.attendance_record.enrollment.student.full_name} "
            f"from {segment.attendance_record.enrollment.enrollment_code}."
        ),
        before_data=before,
        after_data=_segment_snapshot(segment),
    )
    return segment


@transaction.atomic
def correct_segment(
    segment,
    *,
    actor=None,
    reason,
    check_in,
    check_out,
    trainer=None,
    notes="",
):
    """Correct a time segment while preserving a reasoned audit trail."""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A correction reason is required."})
    _validate_aware(check_in, "check_in")
    if check_out is not None:
        _validate_aware(check_out, "check_out")
    now = timezone.now()
    if check_in > now:
        raise ValidationError({"check_in": "Check-in cannot be in the future."})
    if check_out is not None and check_out > now:
        raise ValidationError({"check_out": "Check-out cannot be in the future."})

    segment_id = getattr(segment, "pk", segment)
    try:
        segment = (
            AttendanceSegment.objects.select_for_update()
            .select_related(
                "attendance_record__enrollment__student",
                "attendance_record__enrollment__branch",
                "trainer",
            )
            .get(pk=segment_id)
        )
    except AttendanceSegment.DoesNotExist as error:
        raise ValidationError(
            {"attendance_segment": "Attendance segment does not exist."}
        ) from error
    AttendanceRecord.objects.select_for_update().get(
        pk=segment.attendance_record_id
    )

    trainer_id = getattr(trainer, "pk", trainer)
    trainer_instance = None
    if trainer_id:
        try:
            trainer_instance = Staff.objects.get(pk=trainer_id)
        except Staff.DoesNotExist as error:
            raise ValidationError({"trainer": "Trainer does not exist."}) from error

    before = _segment_snapshot(segment)
    segment.check_in = check_in
    segment.check_out = check_out
    segment.trainer = trainer_instance
    segment.notes = (notes or "").strip()
    segment.full_clean()
    after = _segment_snapshot(segment)
    if before == after:
        raise ValidationError("No attendance segment values were changed.")
    with _allow_attendance_history_mutation():
        segment.save(
            update_fields=(
                "check_in",
                "check_out",
                "trainer",
                "notes",
                "updated_at",
            )
        )
    log_event(
        action="ATTENDANCE_SEGMENT_CORRECTION",
        obj=segment,
        user=actor,
        description=f"Corrected attendance segment: {reason}",
        before_data=before,
        after_data=after,
    )
    return segment


@transaction.atomic
def mark_status(
    enrollment,
    on_date,
    status,
    *,
    actor=None,
    notes="",
):
    """Create or correct the daily status without adding a time segment."""
    _validate_date(on_date)
    if status not in AttendanceRecord.Status.values:
        raise ValidationError({"status": "Select a valid attendance status."})
    enrollment = _get_locked_enrollment(enrollment)
    _validate_active_enrollment(enrollment)
    defaults = _record_defaults(
        enrollment,
        on_date,
        actor,
        status=status,
        notes=notes,
    )
    record, created = AttendanceRecord.objects.select_for_update().get_or_create(
        enrollment=enrollment,
        date=on_date,
        defaults=defaults,
    )
    if created:
        record.full_clean()
        with _allow_attendance_history_mutation():
            record.save()
        log_event(
            action="ATTENDANCE_CREATE",
            obj=record,
            user=actor,
            description=(
                f"Created {record.get_status_display().lower()} attendance for "
                f"{enrollment.enrollment_code} on {on_date:%d-%m-%Y}."
            ),
            after_data=_record_snapshot(record),
        )
        return record

    before = _record_snapshot(record)
    record.status = status
    record.notes = (notes or "").strip()
    record.full_clean()
    after = _record_snapshot(record)
    if before == after:
        return record
    with _allow_attendance_history_mutation():
        record.save(update_fields=("status", "notes", "updated_at"))
    log_event(
        action="ATTENDANCE_STATUS_CORRECTION",
        obj=record,
        user=actor,
        description=(
            f"Corrected attendance status for {enrollment.enrollment_code} "
            f"on {on_date:%d-%m-%Y}."
        ),
        before_data=before,
        after_data=after,
    )
    return record


@transaction.atomic
def correct_record(
    record,
    *,
    actor=None,
    reason,
    status=None,
    scheduled_start_snapshot=_UNSET,
    scheduled_end_snapshot=_UNSET,
    source=None,
    notes=None,
):
    """Apply a controlled correction and append its before/after audit event."""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A correction reason is required."})
    record = _get_locked_record(record)
    before = _record_snapshot(record)

    if status is not None:
        if status not in AttendanceRecord.Status.values:
            raise ValidationError({"status": "Select a valid attendance status."})
        record.status = status
    if scheduled_start_snapshot is not _UNSET:
        record.scheduled_start_snapshot = scheduled_start_snapshot
    if scheduled_end_snapshot is not _UNSET:
        record.scheduled_end_snapshot = scheduled_end_snapshot
    if source is not None:
        if source not in AttendanceRecord.Source.values:
            raise ValidationError({"source": "Select a valid attendance source."})
        record.source = source
    if notes is not None:
        record.notes = (notes or "").strip()

    record.full_clean()
    after = _record_snapshot(record)
    if before == after:
        raise ValidationError("No attendance values were changed.")
    with _allow_attendance_history_mutation():
        record.save(
            update_fields=(
                "status",
                "scheduled_start_snapshot",
                "scheduled_end_snapshot",
                "source",
                "notes",
                "updated_at",
            )
        )
    log_event(
        action="ATTENDANCE_CORRECTION",
        obj=record,
        user=actor,
        description=f"Corrected attendance record: {reason}",
        before_data=before,
        after_data=after,
    )
    return record


@transaction.atomic
def record_topic(
    record,
    topic,
    *,
    actor=None,
    coverage_status=AttendanceTopic.CoverageStatus.COVERED,
    notes="",
):
    """Create or correct topic coverage for an attendance record."""
    record = _get_locked_record(record)
    topic_id = getattr(topic, "pk", topic)
    try:
        topic = CourseTopic.objects.select_related("module__course").get(pk=topic_id)
    except CourseTopic.DoesNotExist as error:
        raise ValidationError({"topic": "Course topic does not exist."}) from error
    if coverage_status not in AttendanceTopic.CoverageStatus.values:
        raise ValidationError(
            {"coverage_status": "Select a valid coverage status."}
        )

    try:
        attendance_topic = AttendanceTopic.objects.select_for_update().get(
            attendance_record=record,
            topic=topic,
        )
    except AttendanceTopic.DoesNotExist:
        attendance_topic = AttendanceTopic(
            attendance_record=record,
            topic=topic,
            coverage_status=coverage_status,
            notes=(notes or "").strip(),
        )
        attendance_topic.full_clean()
        attendance_topic.save()
        log_event(
            action="ATTENDANCE_TOPIC_CREATE",
            obj=attendance_topic,
            user=actor,
            description=f'Recorded topic "{topic.title}" for attendance.',
            after_data=_topic_snapshot(attendance_topic),
        )
        return attendance_topic

    before = _topic_snapshot(attendance_topic)
    attendance_topic.coverage_status = coverage_status
    attendance_topic.notes = (notes or "").strip()
    attendance_topic.full_clean()
    after = _topic_snapshot(attendance_topic)
    if before == after:
        return attendance_topic
    with _allow_attendance_history_mutation():
        attendance_topic.save(
            update_fields=("coverage_status", "notes", "updated_at")
        )
    log_event(
        action="ATTENDANCE_TOPIC_CORRECTION",
        obj=attendance_topic,
        user=actor,
        description=f'Corrected coverage for topic "{topic.title}".',
        before_data=before,
        after_data=after,
    )
    return attendance_topic


def total_attended_duration(record):
    """Return the sum of all completed segments for a record."""
    record_id = getattr(record, "pk", record)
    durations = AttendanceSegment.objects.filter(
        attendance_record_id=record_id,
        check_out__isnull=False,
    ).values_list("check_in", "check_out")
    return sum((check_out - check_in for check_in, check_out in durations), timedelta())
