from dataclasses import dataclass
from datetime import date as date_type, datetime

from django.db.models import Q

from students.models import Student

from .access import scope_enrollment_queryset
from .models import Enrollment, ScheduleException, StudentSchedule


class ExpectedSessionSource:
    SCHEDULED = "SCHEDULED"
    RESCHEDULED = "RESCHEDULED"
    EXTRA = "EXTRA"


@dataclass(frozen=True, slots=True)
class ExpectedSession:
    enrollment: Enrollment
    date: date_type
    start_time: object
    end_time: object
    source: str
    schedule: StudentSchedule | None = None
    exception: ScheduleException | None = None
    original_date: date_type | None = None

    @property
    def student(self):
        return self.enrollment.student

    @property
    def course(self):
        return self.enrollment.course

    @property
    def branch(self):
        return self.enrollment.branch


def expected_sessions_for_date(on_date, *, branch=None, user=None, enrollment=None):
    """Return the current operational expectation for one calendar date.

    Recurring schedule ranges are inclusive. Because ScheduleException belongs
    CANCELLED and RESCHEDULED modify the one recurring row selected through
    source_schedule. EXTRA sessions remain independent. An ad-hoc enrollment
    has no recurring output but can appear through an EXTRA exception.

    Results are immutable DTOs ordered by time and enrollment identity. This is
    an operational projection based on current active flags, not a historical
    snapshot of what the system would have shown before later deactivations.
    """
    if not isinstance(on_date, date_type) or isinstance(on_date, datetime):
        raise TypeError("on_date must be a datetime.date instance.")

    enrollment_queryset = Enrollment.objects.filter(
        status=Enrollment.Status.ACTIVE,
        join_date__lte=on_date,
        student__status=Student.Status.ACTIVE,
    )
    enrollment_queryset = scope_enrollment_queryset(
        enrollment_queryset,
        user=user,
        branch=branch,
    )
    if enrollment is not None:
        enrollment_id = getattr(enrollment, "pk", enrollment)
        enrollment_queryset = enrollment_queryset.filter(pk=enrollment_id)

    schedules = list(
        StudentSchedule.objects.filter(
            enrollment__in=enrollment_queryset,
            is_active=True,
            day_of_week=on_date.weekday(),
            effective_from__lte=on_date,
        )
        .filter(Q(effective_until__isnull=True) | Q(effective_until__gte=on_date))
        .select_related(
            "enrollment__student",
            "enrollment__course",
            "enrollment__branch",
            "enrollment__primary_trainer",
        )
    )

    exceptions = list(
        ScheduleException.objects.filter(
            enrollment__in=enrollment_queryset,
            is_active=True,
        )
        .filter(Q(original_date=on_date) | Q(target_date=on_date))
        .select_related(
            "enrollment__student",
            "enrollment__course",
            "enrollment__branch",
            "enrollment__primary_trainer",
            "created_by",
            "source_schedule",
        )
    )

    suppressed_schedule_ids = {
        exception.source_schedule_id
        for exception in exceptions
        if exception.exception_type
        in (
            ScheduleException.ExceptionType.CANCELLED,
            ScheduleException.ExceptionType.RESCHEDULED,
        )
        and exception.original_date == on_date
        and _source_occurrence_is_valid(exception)
    }

    sessions = []
    for schedule in schedules:
        if schedule.pk in suppressed_schedule_ids:
            continue
        sessions.append(
            ExpectedSession(
                enrollment=schedule.enrollment,
                date=on_date,
                start_time=schedule.start_time,
                end_time=schedule.end_time,
                source=ExpectedSessionSource.SCHEDULED,
                schedule=schedule,
            )
        )

    for exception in exceptions:
        if exception.target_date != on_date:
            continue
        if exception.exception_type == ScheduleException.ExceptionType.RESCHEDULED:
            if not _source_occurrence_is_valid(exception):
                continue
            source = ExpectedSessionSource.RESCHEDULED
        elif exception.exception_type == ScheduleException.ExceptionType.EXTRA:
            source = ExpectedSessionSource.EXTRA
        else:
            continue
        sessions.append(
            ExpectedSession(
                enrollment=exception.enrollment,
                date=on_date,
                start_time=exception.new_start_time,
                end_time=exception.new_end_time,
                source=source,
                exception=exception,
                original_date=exception.original_date,
            )
        )

    source_order = {
        ExpectedSessionSource.SCHEDULED: 0,
        ExpectedSessionSource.RESCHEDULED: 1,
        ExpectedSessionSource.EXTRA: 2,
    }
    sessions.sort(
        key=lambda session: (
            session.start_time,
            session.end_time,
            session.enrollment.enrollment_code,
            source_order[session.source],
            session.schedule.pk if session.schedule else session.exception.pk,
        )
    )
    return tuple(sessions)


def _source_occurrence_is_valid(exception):
    schedule = exception.source_schedule
    original_date = exception.original_date
    if schedule is None or original_date is None or not schedule.is_active:
        return False
    if schedule.enrollment_id != exception.enrollment_id:
        return False
    if original_date.weekday() != schedule.day_of_week:
        return False
    if original_date < schedule.effective_from:
        return False
    if schedule.effective_until and original_date > schedule.effective_until:
        return False
    return True
