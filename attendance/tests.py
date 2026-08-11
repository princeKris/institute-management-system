from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import Course, CourseModule, CourseTopic
from audit.models import AuditLog
from core.models import Branch
from enrollments.models import Enrollment, ScheduleException, StudentSchedule
from progress.models import EnrollmentTopicProgress
from staff.models import Staff
from students.models import Student, StudentCategory

from .models import (
    AttendanceRecord,
    AttendanceRecordDeletionError,
    AttendanceSegment,
    AttendanceTopic,
)
from .services import (
    check_in,
    check_out,
    correct_record,
    mark_status,
    record_topic,
    total_attended_duration,
)


MONDAY = date(2026, 8, 3)


class AttendanceFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.branch = Branch.objects.create(branch_code="MAIN", branch_name="Main")
        cls.other_branch = Branch.objects.create(
            branch_code="NORTH", branch_name="North"
        )
        cls.category = StudentCategory.objects.create(name="College Student")
        cls.student = Student.objects.create(
            first_name="Anita",
            last_name="Rao",
            phone="9876543210",
            category=cls.category,
            branch=cls.branch,
            joining_date=MONDAY,
        )
        cls.other_student = Student.objects.create(
            first_name="Rohan",
            last_name="Sen",
            phone="9123456780",
            category=cls.category,
            branch=cls.other_branch,
            joining_date=MONDAY,
        )
        cls.course = Course.objects.create(
            course_code="DCA",
            name="Diploma in Computer Applications",
            default_fee=Decimal("12000.00"),
        )
        cls.other_course = Course.objects.create(
            course_code="PY",
            name="Python",
            default_fee=Decimal("8000.00"),
        )
        cls.module = CourseModule.objects.create(
            course=cls.course,
            title="Computer Fundamentals",
            sequence=1,
        )
        cls.topic = CourseTopic.objects.create(
            module=cls.module,
            title="Operating Systems",
            sequence=1,
        )
        cls.other_module = CourseModule.objects.create(
            course=cls.other_course,
            title="Python Basics",
            sequence=1,
        )
        cls.other_topic = CourseTopic.objects.create(
            module=cls.other_module,
            title="Variables",
            sequence=1,
        )
        cls.trainer = Staff.objects.create(
            staff_code="TR-01",
            first_name="Meera",
            phone="9000000001",
            designation="Trainer",
            joining_date=MONDAY,
            branch=cls.branch,
        )
        cls.other_trainer = Staff.objects.create(
            staff_code="TR-02",
            first_name="Kabir",
            phone="9000000002",
            designation="Trainer",
            joining_date=MONDAY,
            branch=cls.other_branch,
        )
        cls.actor = get_user_model().objects.create_user(
            username="manager",
            password="test-password-123",
        )

    def make_enrollment(self, **overrides):
        values = {
            "student": self.student,
            "course": self.course,
            "branch": self.branch,
            "join_date": MONDAY,
            "primary_trainer": self.trainer,
            "agreed_fee": Decimal("12000.00"),
        }
        values.update(overrides)
        return Enrollment.objects.create(**values)

    def make_schedule(self, enrollment, **overrides):
        values = {
            "enrollment": enrollment,
            "day_of_week": MONDAY.weekday(),
            "start_time": time(10, 0),
            "end_time": time(12, 0),
            "effective_from": MONDAY,
        }
        values.update(overrides)
        return StudentSchedule.objects.create(**values)

    def aware(self, on_date=MONDAY, at_time=time(10, 0)):
        return timezone.make_aware(
            datetime.combine(on_date, at_time),
            timezone.get_current_timezone(),
        )

    def make_record(self, enrollment=None, **overrides):
        enrollment = enrollment or self.make_enrollment()
        values = {
            "enrollment": enrollment,
            "date": MONDAY,
            "status": AttendanceRecord.Status.PRESENT,
            "scheduled_start_snapshot": time(10, 0),
            "scheduled_end_snapshot": time(12, 0),
            "source": AttendanceRecord.Source.SCHEDULED,
            "created_by": self.actor,
        }
        values.update(overrides)
        return AttendanceRecord.objects.create(**values)


class AttendanceModelTests(AttendanceFixtureMixin, TestCase):
    def test_record_is_unique_per_enrollment_and_date(self):
        enrollment = self.make_enrollment()
        self.make_record(enrollment)

        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make_record(enrollment)

    def test_record_validates_snapshot_order_and_joining_date(self):
        enrollment = self.make_enrollment()
        invalid = AttendanceRecord(
            enrollment=enrollment,
            date=date(2026, 8, 2),
            source=AttendanceRecord.Source.WALK_IN,
            scheduled_start_snapshot=time(10),
            scheduled_end_snapshot=time(9),
        )

        with self.assertRaises(ValidationError) as error:
            invalid.full_clean()

        self.assertIn("date", error.exception.message_dict)
        self.assertIn("scheduled_end_snapshot", error.exception.message_dict)

    def test_record_cannot_be_hard_deleted(self):
        record = self.make_record()

        with self.assertRaises(AttendanceRecordDeletionError):
            record.delete()
        with self.assertRaises(AttendanceRecordDeletionError):
            AttendanceRecord.objects.filter(pk=record.pk).delete()

        self.assertTrue(AttendanceRecord.objects.filter(pk=record.pk).exists())

    def test_segment_requires_aware_ordered_non_overlapping_times(self):
        record = self.make_record()
        naive = AttendanceSegment(
            attendance_record=record,
            check_in=datetime(2026, 8, 3, 10),
        )
        with self.assertRaises(ValidationError) as naive_error:
            naive.full_clean()
        self.assertIn("check_in", naive_error.exception.message_dict)

        first = AttendanceSegment.objects.create(
            attendance_record=record,
            check_in=self.aware(at_time=time(10)),
            check_out=self.aware(at_time=time(11)),
            trainer=self.trainer,
        )
        overlap = AttendanceSegment(
            attendance_record=record,
            check_in=self.aware(at_time=time(10, 30)),
            check_out=self.aware(at_time=time(11, 30)),
        )
        with self.assertRaises(ValidationError) as overlap_error:
            overlap.full_clean()
        self.assertIn("check_in", overlap_error.exception.message_dict)
        self.assertEqual(first.duration, timedelta(hours=1))

    def test_segment_rejects_cross_branch_trainer(self):
        record = self.make_record()
        segment = AttendanceSegment(
            attendance_record=record,
            check_in=self.aware(),
            trainer=self.other_trainer,
        )

        with self.assertRaises(ValidationError) as error:
            segment.full_clean()

        self.assertIn("trainer", error.exception.message_dict)

    def test_topic_must_belong_to_enrolled_course_and_be_unique(self):
        record = self.make_record()
        coverage = AttendanceTopic(
            attendance_record=record,
            topic=self.other_topic,
        )
        with self.assertRaises(ValidationError) as wrong_course:
            coverage.full_clean()
        self.assertIn("topic", wrong_course.exception.message_dict)

        AttendanceTopic.objects.create(attendance_record=record, topic=self.topic)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AttendanceTopic.objects.create(
                attendance_record=record,
                topic=self.topic,
            )

    def test_no_staff_attendance_model_exists(self):
        with self.assertRaises(LookupError):
            apps.get_model("attendance", "StaffAttendance")


class AttendanceServiceTests(AttendanceFixtureMixin, TestCase):
    def test_scheduled_check_in_snapshots_schedule_and_audits_creation(self):
        enrollment = self.make_enrollment()
        self.make_schedule(enrollment)

        segment = check_in(
            enrollment,
            actor=self.actor,
            at=self.aware(at_time=time(10, 5)),
            trainer=self.trainer,
        )
        record = segment.attendance_record

        self.assertEqual(record.source, AttendanceRecord.Source.SCHEDULED)
        self.assertEqual(record.scheduled_start_snapshot, time(10))
        self.assertEqual(record.scheduled_end_snapshot, time(12))
        self.assertEqual(segment.trainer, self.trainer)
        self.assertEqual(
            AuditLog.objects.filter(
                action="ATTENDANCE_CREATE",
                object_type="attendance.AttendanceRecord",
                object_id=str(record.pk),
                user=self.actor,
            ).count(),
            1,
        )
        self.assertEqual(
            AuditLog.objects.filter(
                action="ATTENDANCE_CHECK_IN",
                object_id=str(segment.pk),
                user=self.actor,
            ).count(),
            1,
        )

    def test_unscheduled_active_enrollment_can_check_in_as_walk_in(self):
        enrollment = self.make_enrollment()

        segment = check_in(
            enrollment,
            actor=self.actor,
            at=self.aware(at_time=time(9)),
            source=AttendanceRecord.Source.WALK_IN,
        )

        self.assertEqual(
            segment.attendance_record.source,
            AttendanceRecord.Source.WALK_IN,
        )
        self.assertIsNone(segment.attendance_record.scheduled_start_snapshot)

    def test_extra_and_rescheduled_sessions_keep_effective_source(self):
        extra_enrollment = self.make_enrollment()
        ScheduleException.objects.create(
            enrollment=extra_enrollment,
            exception_type=ScheduleException.ExceptionType.EXTRA,
            target_date=MONDAY,
            new_start_time=time(8),
            new_end_time=time(9),
            reason="Extra revision",
            created_by=self.actor,
        )
        extra = check_in(
            extra_enrollment,
            at=self.aware(at_time=time(8)),
        )

        rescheduled_enrollment = self.make_enrollment(course=self.other_course)
        schedule = self.make_schedule(rescheduled_enrollment)
        tuesday = date(2026, 8, 4)
        ScheduleException.objects.create(
            enrollment=rescheduled_enrollment,
            source_schedule=schedule,
            exception_type=ScheduleException.ExceptionType.RESCHEDULED,
            original_date=MONDAY,
            target_date=tuesday,
            new_start_time=time(14),
            new_end_time=time(16),
            reason="Student requested Tuesday",
            created_by=self.actor,
        )
        rescheduled = check_in(
            rescheduled_enrollment,
            at=self.aware(on_date=tuesday, at_time=time(14)),
        )

        self.assertEqual(extra.attendance_record.source, AttendanceRecord.Source.EXTRA)
        self.assertEqual(
            rescheduled.attendance_record.source,
            AttendanceRecord.Source.RESCHEDULED,
        )
        self.assertEqual(
            rescheduled.attendance_record.scheduled_start_snapshot,
            time(14),
        )

    def test_duplicate_open_segment_and_invalid_checkout_are_rejected(self):
        enrollment = self.make_enrollment()
        segment = check_in(enrollment, at=self.aware(at_time=time(10)))

        with self.assertRaises(ValidationError):
            check_in(enrollment, at=self.aware(at_time=time(10, 30)))
        with self.assertRaises(ValidationError):
            check_out(segment, at=self.aware(at_time=time(9, 59)))

        segment.refresh_from_db()
        self.assertIsNone(segment.check_out)

    def test_multiple_segments_and_total_duration(self):
        enrollment = self.make_enrollment()
        first = check_in(enrollment, at=self.aware(at_time=time(9)))
        check_out(first, at=self.aware(at_time=time(10, 15)))
        second = check_in(enrollment, at=self.aware(at_time=time(11)))
        check_out(second, at=self.aware(at_time=time(12, 45)))

        record = first.attendance_record
        self.assertEqual(record.segments.count(), 2)
        self.assertEqual(total_attended_duration(record), timedelta(hours=3))
        self.assertEqual(record.total_duration, timedelta(hours=3))
        self.assertEqual(
            AuditLog.objects.filter(action="ATTENDANCE_CHECK_OUT").count(),
            2,
        )

    def test_open_segment_cannot_be_inserted_before_later_closed_segment(self):
        enrollment = self.make_enrollment()
        segment = check_in(enrollment, at=self.aware(at_time=time(11)))
        check_out(segment, at=self.aware(at_time=time(12)))

        with self.assertRaises(ValidationError) as error:
            check_in(enrollment, at=self.aware(at_time=time(10)))

        self.assertIn("check_in", error.exception.message_dict)

    def test_mark_status_creates_then_audits_correction(self):
        enrollment = self.make_enrollment()
        self.make_schedule(enrollment)
        record = mark_status(
            enrollment,
            MONDAY,
            AttendanceRecord.Status.ABSENT,
            actor=self.actor,
        )

        corrected = mark_status(
            enrollment,
            MONDAY,
            AttendanceRecord.Status.LEAVE,
            actor=self.actor,
            notes="Approved leave",
        )

        self.assertEqual(record.pk, corrected.pk)
        self.assertEqual(corrected.status, AttendanceRecord.Status.LEAVE)
        event = AuditLog.objects.get(
            action="ATTENDANCE_STATUS_CORRECTION",
            object_id=str(record.pk),
        )
        self.assertEqual(event.before_data["status"], "ABSENT")
        self.assertEqual(event.after_data["status"], "LEAVE")

    def test_correction_requires_reason_and_records_before_after(self):
        record = self.make_record(notes="Original")
        with self.assertRaises(ValidationError):
            correct_record(record, actor=self.actor, reason="", notes="Changed")

        corrected = correct_record(
            record,
            actor=self.actor,
            reason="Schedule was entered incorrectly",
            status=AttendanceRecord.Status.LATE,
            notes="Corrected",
        )
        event = AuditLog.objects.get(
            action="ATTENDANCE_CORRECTION",
            object_id=str(record.pk),
        )
        self.assertEqual(corrected.status, AttendanceRecord.Status.LATE)
        self.assertEqual(event.before_data["notes"], "Original")
        self.assertEqual(event.after_data["notes"], "Corrected")
        self.assertIn("Schedule was entered incorrectly", event.description)

    def test_topic_creation_and_correction_are_validated_and_audited(self):
        record = self.make_record()
        coverage = record_topic(
            record,
            self.topic,
            actor=self.actor,
            notes="Introduced",
        )
        corrected = record_topic(
            record,
            self.topic,
            actor=self.actor,
            coverage_status=AttendanceTopic.CoverageStatus.REVIEWED,
            notes="Reviewed exercises",
        )

        self.assertEqual(coverage.pk, corrected.pk)
        self.assertEqual(
            AuditLog.objects.filter(
                action__in=(
                    "ATTENDANCE_TOPIC_CREATE",
                    "ATTENDANCE_TOPIC_CORRECTION",
                ),
                object_id=str(coverage.pk),
            ).count(),
            2,
        )
        self.assertFalse(
            EnrollmentTopicProgress.objects.filter(
                enrollment=record.enrollment,
                topic=self.topic,
            ).exists()
        )
        with self.assertRaises(ValidationError):
            record_topic(record, self.other_topic, actor=self.actor)

    def test_schedule_snapshot_remains_after_schedule_changes(self):
        enrollment = self.make_enrollment()
        schedule = self.make_schedule(enrollment)
        segment = check_in(enrollment, at=self.aware(at_time=time(10)))
        schedule.start_time = time(14)
        schedule.end_time = time(16)
        schedule.save()
        segment.attendance_record.refresh_from_db()

        self.assertEqual(
            segment.attendance_record.scheduled_start_snapshot,
            time(10),
        )


class AttendanceViewTests(AttendanceFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.operator = get_user_model().objects.create_user(
            username="branch-operator",
            password="test-password-123",
        )
        cls.trainer.user = cls.operator
        cls.trainer.save(update_fields=("user", "updated_at"))
        role = Group.objects.create(name="Branch Administrator")
        cls.operator.groups.add(role)
        permissions = Permission.objects.filter(
            content_type__app_label="attendance",
            codename__in=(
                "view_attendancerecord",
                "add_attendancerecord",
                "change_attendancerecord",
                "add_attendancesegment",
                "change_attendancesegment",
                "add_attendancetopic",
            ),
        )
        cls.operator.user_permissions.add(*permissions)

    def setUp(self):
        self.client.force_login(self.operator)

    def make_today_schedule(self, enrollment):
        today = timezone.localdate()
        return StudentSchedule.objects.create(
            enrollment=enrollment,
            day_of_week=today.weekday(),
            start_time=time(9),
            end_time=time(11),
            effective_from=today,
        )

    def test_url_names_are_stable(self):
        enrollment = self.make_enrollment()
        record = AttendanceRecord.objects.create(
            enrollment=enrollment,
            date=timezone.localdate(),
            source=AttendanceRecord.Source.WALK_IN,
        )
        segment = AttendanceSegment.objects.create(
            attendance_record=record,
            check_in=timezone.now(),
        )
        names = {
            "attendance_today": (),
            "attendance_history": (),
            "attendance_detail": (record.pk,),
            "attendance_correct": (record.pk,),
            "attendance_topic_add": (record.pk,),
            "attendance_check_in": (enrollment.pk,),
            "attendance_mark_status": (enrollment.pk,),
            "attendance_check_out": (segment.pk,),
        }
        for name, args in names.items():
            with self.subTest(name=name):
                self.assertTrue(reverse(f"attendance:{name}", args=args))

    def test_anonymous_redirect_and_unprivileged_403(self):
        self.client.logout()
        response = self.client.get(reverse("attendance:attendance_today"))
        self.assertEqual(response.status_code, 302)

        user = get_user_model().objects.create_user(
            username="unprivileged",
            password="test-password-123",
        )
        self.client.force_login(user)
        response = self.client.get(reverse("attendance:attendance_today"))
        self.assertEqual(response.status_code, 403)

    def test_today_view_expected_walkin_search_and_live_states(self):
        expected = self.make_enrollment()
        self.make_today_schedule(expected)
        walk_in = self.make_enrollment(course=self.other_course)

        response = self.client.get(
            reverse("attendance:attendance_today"),
            {"q": self.student.phone},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["expected_rows"]), 1)
        self.assertContains(response, expected.enrollment_code)
        self.assertContains(response, walk_in.enrollment_code)
        self.assertEqual(len(response.context["not_arrived"]), 1)

    def test_check_in_and_check_out_post_workflow(self):
        enrollment = self.make_enrollment()

        check_in_response = self.client.post(
            reverse("attendance:attendance_check_in", args=(enrollment.pk,)),
            {"trainer": self.trainer.pk},
        )
        segment = AttendanceSegment.objects.get(
            attendance_record__enrollment=enrollment
        )
        self.assertRedirects(
            check_in_response,
            reverse("attendance:attendance_today"),
        )
        self.assertIsNone(segment.check_out)

        check_out_response = self.client.post(
            reverse("attendance:attendance_check_out", args=(segment.pk,))
        )
        segment.refresh_from_db()
        self.assertEqual(check_out_response.status_code, 302)
        self.assertIsNotNone(segment.check_out)

    def test_history_detail_and_correction_render(self):
        enrollment = self.make_enrollment()
        record = AttendanceRecord.objects.create(
            enrollment=enrollment,
            date=timezone.localdate(),
            source=AttendanceRecord.Source.WALK_IN,
            status=AttendanceRecord.Status.PRESENT,
            created_by=self.operator,
        )

        history = self.client.get(reverse("attendance:attendance_history"))
        detail = self.client.get(record.get_absolute_url())
        correction = self.client.get(
            reverse("attendance:attendance_correct", args=(record.pk,))
        )

        self.assertContains(history, enrollment.enrollment_code)
        self.assertContains(detail, self.student.full_name)
        self.assertContains(correction, "Save audited correction")

    def test_cross_branch_records_and_actions_return_404(self):
        other_enrollment = self.make_enrollment(
            student=self.other_student,
            branch=self.other_branch,
            primary_trainer=self.other_trainer,
        )
        record = AttendanceRecord.objects.create(
            enrollment=other_enrollment,
            date=timezone.localdate(),
            source=AttendanceRecord.Source.WALK_IN,
        )

        detail = self.client.get(record.get_absolute_url())
        correction = self.client.get(
            reverse("attendance:attendance_correct", args=(record.pk,))
        )
        check_in_attempt = self.client.post(
            reverse("attendance:attendance_check_in", args=(other_enrollment.pk,))
        )

        self.assertEqual(detail.status_code, 404)
        self.assertEqual(correction.status_code, 404)
        self.assertEqual(check_in_attempt.status_code, 404)
        self.assertFalse(record.segments.exists())

    def test_correction_post_updates_and_audits_record(self):
        enrollment = self.make_enrollment()
        record = AttendanceRecord.objects.create(
            enrollment=enrollment,
            date=timezone.localdate(),
            source=AttendanceRecord.Source.WALK_IN,
            status=AttendanceRecord.Status.PRESENT,
        )

        response = self.client.post(
            reverse("attendance:attendance_correct", args=(record.pk,)),
            {
                "status": AttendanceRecord.Status.LATE,
                "source": AttendanceRecord.Source.WALK_IN,
                "scheduled_start_snapshot": "",
                "scheduled_end_snapshot": "",
                "notes": "Corrected",
                "reason": "Arrival was recorded late",
            },
        )

        record.refresh_from_db()
        self.assertRedirects(response, record.get_absolute_url())
        self.assertEqual(record.status, AttendanceRecord.Status.LATE)
        self.assertTrue(
            AuditLog.objects.filter(
                action="ATTENDANCE_CORRECTION",
                object_id=str(record.pk),
                user=self.operator,
            ).exists()
        )
