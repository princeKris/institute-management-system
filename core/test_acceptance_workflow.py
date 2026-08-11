"""Cross-app acceptance test for the Version 1 institute workflow.

This deliberately reads like a user-acceptance scenario instead of duplicating
the smaller model and view tests in each app.  It proves that the central
Student -> Enrollment -> Schedule -> Attendance -> Progress -> Fees chain
works when all applications are installed together.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import StringIO

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import URLResolver, get_resolver, reverse
from django.utils import timezone

from academics.models import Course, CourseModule, CourseTopic
from attendance.models import AttendanceRecord, AttendanceTopic
from attendance.services import (
    check_in,
    check_out,
    correct_record,
    record_topic,
    total_attended_duration,
)
from audit.models import AuditLog
from core.models import Branch
from enrollments.models import Enrollment, ScheduleException, StudentSchedule
from enrollments.services import ExpectedSessionSource, expected_sessions_for_date
from fees.models import FeeAccount, FinancialRecordImmutableError, Payment
from fees.services import (
    create_fee_account,
    record_payment,
    replace_installment_plan,
    void_payment,
)
from progress.models import EnrollmentTopicProgress
from progress.services import progress_summary, update_topic_progress
from staff.models import Staff
from staff.services import set_staff_active
from students.models import Student, StudentCategory


class InstituteV1AcceptanceWorkflowTests(TestCase):
    """Demonstrate acceptance criteria 1-13 and 16-17 as one workflow.

    Criteria 14 (a second physical PC can reach the server) and the operational
    portion of 15 (an administrator performs a real off-server restore drill)
    require deployment-environment observation.  Their scripts, safeguards,
    and isolated backup verification have dedicated automated tests elsewhere.
    """

    monday = date(2024, 1, 1)
    tuesday = date(2024, 1, 2)
    wednesday = date(2024, 1, 3)
    saturday = date(2024, 1, 6)

    def aware(self, on_date, at_time):
        return timezone.make_aware(
            datetime.combine(on_date, at_time),
            timezone.get_current_timezone(),
        )

    def save_valid(self, instance):
        instance.full_clean()
        instance.save()
        return instance

    def application_routes(self, patterns=None, prefix=""):
        patterns = patterns if patterns is not None else get_resolver().url_patterns
        for pattern in patterns:
            route = f"{prefix}{pattern.pattern}"
            if isinstance(pattern, URLResolver):
                yield from self.application_routes(pattern.url_patterns, route)
            else:
                yield route

    def test_complete_student_learning_and_financial_lifecycle(self):
        # The shipped bootstrap is part of the acceptance surface: it creates
        # adjustable groups and does not grant trainers financial write access.
        call_command("bootstrap_institute", verbosity=0, stdout=StringIO())
        manager = get_user_model().objects.create_superuser(
            username="acceptance-manager",
            email="manager@example.test",
            password="safe-test-password",
        )
        trainer_user = get_user_model().objects.create_user(
            username="acceptance-trainer",
            email="trainer@example.test",
            password="safe-test-password",
        )
        trainer_user.groups.add(Group.objects.get(name="Trainer"))

        branch = Branch.objects.create(
            branch_code="UAT",
            branch_name="Acceptance Branch",
        )
        trainer = self.save_valid(
            Staff(
                staff_code="TR-UAT-01",
                user=trainer_user,
                first_name="Meera",
                last_name="Trainer",
                phone="9876543210",
                designation="Trainer",
                joining_date=self.monday,
                qualification="MCA",
                specialization="Programming",
                branch=branch,
            )
        )

        # AC 1-2: a configurable category, one person record, two independent
        # course enrollments.  The custom category proves this is not an enum.
        category = self.save_valid(
            StudentCategory(
                name="Weekend and Evening Learner",
                description="Created by an administrator for local needs.",
            )
        )
        student = self.save_valid(
            Student(
                reference_number="LEGACY-UAT-01",
                first_name="Asha",
                last_name="Kumar",
                phone="9123456780",
                email="asha@example.test",
                category=category,
                branch=branch,
                joining_date=self.monday,
            )
        )
        self.assertRegex(student.student_code, r"^IMM-\d{4}-[A-Z2-9]{4}$")

        weekday_course = self.save_valid(
            Course(
                course_code="UAT-WEEKDAY",
                name="Weekday Programming",
                planned_training_hours=Decimal("10.00"),
                default_fee=Decimal("6000.00"),
            )
        )
        weekend_course = self.save_valid(
            Course(
                course_code="UAT-SATURDAY",
                name="Saturday Data Skills",
                planned_training_hours=Decimal("20.00"),
                default_fee=Decimal("10000.00"),
            )
        )
        weekday_module = self.save_valid(
            CourseModule(
                course=weekday_course,
                title="Programming essentials",
                sequence=1,
            )
        )
        weekday_topic = self.save_valid(
            CourseTopic(
                module=weekday_module,
                title="Control flow",
                sequence=1,
            )
        )
        weekend_module = self.save_valid(
            CourseModule(
                course=weekend_course,
                title="Data essentials",
                sequence=1,
            )
        )
        weekend_topic_one = self.save_valid(
            CourseTopic(
                module=weekend_module,
                title="Importing data",
                sequence=1,
            )
        )
        self.save_valid(
            CourseTopic(
                module=weekend_module,
                title="Cleaning data",
                sequence=2,
            )
        )

        weekday_enrollment = self.save_valid(
            Enrollment(
                student=student,
                course=weekday_course,
                branch=branch,
                join_date=self.monday,
                primary_trainer=trainer,
                agreed_fee=Decimal("6000.00"),
                discount_amount=Decimal("0.00"),
            )
        )
        weekend_enrollment = self.save_valid(
            Enrollment(
                student=student,
                course=weekend_course,
                branch=branch,
                join_date=self.monday,
                primary_trainer=trainer,
                agreed_fee=Decimal("10000.00"),
                discount_amount=Decimal("1000.00"),
            )
        )
        weekday_account = create_fee_account(weekday_enrollment, actor=manager)
        weekend_account = create_fee_account(weekend_enrollment, actor=manager)
        self.assertEqual(Student.objects.count(), 1)
        self.assertEqual(student.enrollments.count(), 2)
        self.assertEqual(FeeAccount.objects.count(), 2)
        self.assertEqual(weekday_account.enrollment_id, weekday_enrollment.pk)
        self.assertEqual(weekend_account.final_fee, Decimal("9000.00"))

        # AC 3-4: recurring schedules support weekday two-hour sessions and a
        # separate seven-hour Saturday enrollment for the same student.
        weekday_schedules = {}
        for day_of_week in range(
            StudentSchedule.Weekday.MONDAY,
            StudentSchedule.Weekday.FRIDAY + 1,
        ):
            weekday_schedules[day_of_week] = self.save_valid(
                StudentSchedule(
                    enrollment=weekday_enrollment,
                    day_of_week=day_of_week,
                    start_time=time(10, 0),
                    end_time=time(12, 0),
                    effective_from=self.monday,
                )
            )
        saturday_schedule = self.save_valid(
            StudentSchedule(
                enrollment=weekend_enrollment,
                day_of_week=StudentSchedule.Weekday.SATURDAY,
                start_time=time(10, 0),
                end_time=time(17, 0),
                effective_from=self.monday,
            )
        )
        self.assertEqual(len(weekday_schedules), 5)
        saturday_sessions = expected_sessions_for_date(self.saturday, branch=branch)
        self.assertEqual(len(saturday_sessions), 1)
        self.assertEqual(saturday_sessions[0].enrollment.pk, weekend_enrollment.pk)
        self.assertEqual(saturday_sessions[0].start_time, time(10, 0))
        self.assertEqual(saturday_sessions[0].end_time, time(17, 0))

        # AC 6 and one-off-change workflow: rescheduling this Monday suppresses
        # only that occurrence and leaves every recurring row byte-for-byte
        # unchanged.  Tuesday still has its normal session plus the moved one.
        recurring_before = tuple(
            StudentSchedule.objects.filter(enrollment=weekday_enrollment)
            .order_by("pk")
            .values_list(
                "pk",
                "day_of_week",
                "start_time",
                "end_time",
                "effective_from",
                "effective_until",
                "is_active",
            )
        )
        exception = self.save_valid(
            ScheduleException(
                enrollment=weekday_enrollment,
                source_schedule=weekday_schedules[StudentSchedule.Weekday.MONDAY],
                original_date=self.monday,
                target_date=self.tuesday,
                exception_type=ScheduleException.ExceptionType.RESCHEDULED,
                new_start_time=time(14, 0),
                new_end_time=time(16, 0),
                reason="One-day lab maintenance",
                created_by=manager,
            )
        )
        recurring_after = tuple(
            StudentSchedule.objects.filter(enrollment=weekday_enrollment)
            .order_by("pk")
            .values_list(
                "pk",
                "day_of_week",
                "start_time",
                "end_time",
                "effective_from",
                "effective_until",
                "is_active",
            )
        )
        self.assertEqual(recurring_after, recurring_before)
        self.assertFalse(
            any(
                item.enrollment.pk == weekday_enrollment.pk
                for item in expected_sessions_for_date(self.monday, branch=branch)
            )
        )
        moved_sessions = [
            item
            for item in expected_sessions_for_date(self.tuesday, branch=branch)
            if item.enrollment.pk == weekday_enrollment.pk
        ]
        self.assertEqual(len(moved_sessions), 2)
        self.assertEqual(
            {item.source for item in moved_sessions},
            {
                ExpectedSessionSource.SCHEDULED,
                ExpectedSessionSource.RESCHEDULED,
            },
        )
        self.assertEqual(exception.source_schedule_id, weekday_schedules[0].pk)

        # AC 5 and 7: the Saturday enrollment walks in on Tuesday.  Two closed,
        # non-overlapping segments total exactly three hours; an invalid early
        # checkout is rejected without corrupting the open segment.
        first_segment = check_in(
            weekend_enrollment,
            actor=trainer_user,
            at=self.aware(self.tuesday, time(8, 30)),
            trainer=trainer,
            notes="Unscheduled morning practice",
        )
        with self.assertRaises(ValidationError):
            check_out(
                first_segment,
                actor=trainer_user,
                at=self.aware(self.tuesday, time(8, 0)),
            )
        first_segment.refresh_from_db()
        self.assertIsNone(first_segment.check_out)
        check_out(
            first_segment,
            actor=trainer_user,
            at=self.aware(self.tuesday, time(9, 45)),
        )
        second_segment = check_in(
            weekend_enrollment,
            actor=trainer_user,
            at=self.aware(self.tuesday, time(11, 0)),
            trainer=trainer,
        )
        check_out(
            second_segment,
            actor=trainer_user,
            at=self.aware(self.tuesday, time(12, 45)),
        )
        walk_in_record = first_segment.attendance_record
        walk_in_record.refresh_from_db()
        self.assertEqual(walk_in_record.source, AttendanceRecord.Source.WALK_IN)
        self.assertEqual(walk_in_record.created_by_id, trainer_user.pk)
        self.assertIsNone(walk_in_record.scheduled_start_snapshot)
        self.assertEqual(walk_in_record.segments.count(), 2)
        self.assertEqual(walk_in_record.total_duration, timedelta(hours=3))
        self.assertEqual(total_attended_duration(walk_in_record), timedelta(hours=3))
        self.assertEqual(
            set(walk_in_record.segments.values_list("trainer_id", flat=True)),
            {trainer.pk},
        )

        # AC 8-9: attendance topic coverage and enrollment progress are related
        # evidence but independent records.  Covering a topic does not silently
        # complete it; an explicit trainer update produces 50% syllabus progress
        # while the separate training-hours calculation is 3/20 = 15%.
        coverage = record_topic(
            walk_in_record,
            weekend_topic_one,
            actor=trainer_user,
            coverage_status=AttendanceTopic.CoverageStatus.PRACTICED,
            notes="Imported two sample files",
        )
        self.assertFalse(
            EnrollmentTopicProgress.objects.filter(
                enrollment=weekend_enrollment,
                topic=weekend_topic_one,
            ).exists()
        )
        topic_progress = update_topic_progress(
            weekend_enrollment,
            weekend_topic_one,
            status=EnrollmentTopicProgress.Status.COMPLETED,
            actor=trainer_user,
            started_at=self.tuesday,
            completed_at=self.tuesday,
            trainer=trainer,
            notes="Competency demonstrated independently",
        )
        summary = progress_summary(weekend_enrollment)
        self.assertEqual(coverage.attendance_record_id, walk_in_record.pk)
        self.assertEqual(topic_progress.status, EnrollmentTopicProgress.Status.COMPLETED)
        self.assertEqual(summary.academic_percentage, Decimal("50.00"))
        self.assertEqual(summary.attended_hours, Decimal("3.00"))
        self.assertEqual(summary.training_hours_percentage, Decimal("15.00"))
        self.assertNotEqual(
            summary.academic_percentage,
            summary.training_hours_percentage,
        )

        # AC 16: a controlled correction requires a reason and records before /
        # after state in the immutable audit trail.
        correct_record(
            walk_in_record,
            actor=manager,
            reason="Reception confirmed late arrival classification",
            status=AttendanceRecord.Status.LATE,
            notes="Corrected after register review",
        )
        attendance_audit = AuditLog.objects.get(
            action="ATTENDANCE_CORRECTION",
            object_type="attendance.AttendanceRecord",
            object_id=str(walk_in_record.pk),
        )
        self.assertEqual(attendance_audit.before_data["status"], "PRESENT")
        self.assertEqual(attendance_audit.after_data["status"], "LATE")
        self.assertEqual(attendance_audit.user_id, manager.pk)

        # AC 17: a scheduled attendance snapshot remains 10:00-12:00 after its
        # recurring Wednesday row is later changed to 11:00-13:00.
        scheduled_segment = check_in(
            weekday_enrollment,
            actor=trainer_user,
            at=self.aware(self.wednesday, time(10, 0)),
            trainer=trainer,
        )
        check_out(
            scheduled_segment,
            actor=trainer_user,
            at=self.aware(self.wednesday, time(12, 0)),
        )
        scheduled_record = scheduled_segment.attendance_record
        scheduled_record.refresh_from_db()
        self.assertEqual(scheduled_record.source, AttendanceRecord.Source.SCHEDULED)
        self.assertEqual(scheduled_record.scheduled_start_snapshot, time(10, 0))
        self.assertEqual(scheduled_record.scheduled_end_snapshot, time(12, 0))
        wednesday_schedule = weekday_schedules[StudentSchedule.Weekday.WEDNESDAY]
        wednesday_schedule.start_time = time(11, 0)
        wednesday_schedule.end_time = time(13, 0)
        self.save_valid(wednesday_schedule)
        scheduled_record.refresh_from_db()
        self.assertEqual(scheduled_record.scheduled_start_snapshot, time(10, 0))
        self.assertEqual(scheduled_record.scheduled_end_snapshot, time(12, 0))

        # New-admission / fee workflow and AC 10-11: optional installments total
        # the snapshotted fee, a receipt updates totals immediately, issued rows
        # cannot be deleted, and voiding restores the balance with an audit event.
        installments = replace_installment_plan(
            weekend_account,
            (
                {
                    "title": "Admission installment",
                    "due_date": self.tuesday,
                    "amount": Decimal("4500.00"),
                },
                {
                    "title": "Final installment",
                    "due_date": date(2024, 2, 1),
                    "amount": Decimal("4500.00"),
                },
            ),
            actor=manager,
        )
        self.assertEqual(len(installments), 2)
        payment = record_payment(
            weekend_account,
            amount=Decimal("2500.00"),
            payment_date=self.tuesday,
            payment_mode=Payment.Mode.UPI,
            reference_number="UAT-REFERENCE-001",
            actor=manager,
            notes="Admission payment",
        )
        self.assertRegex(payment.receipt_number, r"^RCP-\d{4}-[A-Z2-9]{8}$")
        account_totals = FeeAccount.objects.with_totals().get(pk=weekend_account.pk)
        self.assertEqual(account_totals.paid_total, Decimal("2500.00"))
        self.assertEqual(account_totals.balance, Decimal("6500.00"))
        self.assertEqual(account_totals.get_fee_status(), "PARTIALLY_PAID")
        with self.assertRaises(FinancialRecordImmutableError):
            payment.delete()
        with self.assertRaises(FinancialRecordImmutableError):
            Payment.objects.filter(pk=payment.pk).delete()

        void_result = void_payment(
            payment,
            actor=manager,
            reason="Receipt entered against the wrong bank transaction",
        )
        self.assertTrue(void_result.changed)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.VOID)
        self.assertTrue(payment.void_reason)
        voided_totals = FeeAccount.objects.with_totals().get(pk=weekend_account.pk)
        self.assertEqual(voided_totals.paid_total, Decimal("0.00"))
        self.assertEqual(voided_totals.balance, Decimal("9000.00"))
        self.assertTrue(
            AuditLog.objects.filter(
                action="PAYMENT_CREATE",
                object_type="fees.Payment",
                object_id=str(payment.pk),
            ).exists()
        )
        payment_void_audit = AuditLog.objects.get(
            action="PAYMENT_VOID",
            object_type="fees.Payment",
            object_id=str(payment.pk),
        )
        self.assertEqual(payment_void_audit.before_data["balance"], "6500.00")
        self.assertEqual(payment_void_audit.after_data["balance"], "9000.00")

        # Course list-price changes do not rewrite enrollment/account/payment
        # history (the fee half of AC 17).
        weekend_course.default_fee = Decimal("15000.00")
        self.save_valid(weekend_course)
        weekend_enrollment.refresh_from_db()
        weekend_account.refresh_from_db()
        self.assertEqual(weekend_enrollment.agreed_fee, Decimal("10000.00"))
        self.assertEqual(weekend_enrollment.final_fee, Decimal("9000.00"))
        self.assertEqual(weekend_account.final_fee, Decimal("9000.00"))
        self.assertEqual(payment.amount, Decimal("2500.00"))

        # AC 13: bootstrap's Trainer role can work with attendance/progress but
        # cannot view or mutate fee data by default.  Service-layer enforcement
        # rejects a forged direct payment attempt, not only a hidden menu link.
        trainer_user = get_user_model().objects.get(pk=trainer_user.pk)
        self.assertTrue(trainer_user.has_perm("attendance.add_attendancesegment"))
        self.assertTrue(
            trainer_user.has_perm("progress.change_enrollmenttopicprogress")
        )
        self.assertFalse(trainer_user.has_perm("fees.view_feeaccount"))
        self.assertFalse(trainer_user.has_perm("fees.add_payment"))
        self.assertFalse(trainer_user.has_perm("fees.void_payment"))
        with self.assertRaises(PermissionDenied):
            record_payment(
                weekend_account,
                amount=Decimal("100.00"),
                payment_date=self.tuesday,
                payment_mode=Payment.Mode.CASH,
                actor=trainer_user,
            )

        # Course-completion workflow: explicit topic completion is reviewed,
        # then completion and simple certificate details are stored without
        # removing the learner's prior records.
        update_topic_progress(
            weekday_enrollment,
            weekday_topic,
            status=EnrollmentTopicProgress.Status.COMPLETED,
            actor=trainer_user,
            started_at=self.wednesday,
            completed_at=self.wednesday,
            trainer=trainer,
        )
        self.assertEqual(
            progress_summary(weekday_enrollment).academic_percentage,
            Decimal("100.00"),
        )
        weekday_enrollment.status = Enrollment.Status.COMPLETED
        weekday_enrollment.completion_date = date(2024, 1, 10)
        weekday_enrollment.certificate_status = Enrollment.CertificateStatus.ISSUED
        weekday_enrollment.certificate_number = "CERT-UAT-001"
        weekday_enrollment.certificate_issue_date = date(2024, 1, 11)
        self.save_valid(weekday_enrollment)
        self.assertEqual(weekday_enrollment.status, Enrollment.Status.COMPLETED)
        self.assertTrue(
            AttendanceRecord.objects.filter(enrollment=weekday_enrollment).exists()
        )
        self.assertTrue(
            EnrollmentTopicProgress.objects.filter(
                enrollment=weekday_enrollment,
                status=EnrollmentTopicProgress.Status.COMPLETED,
            ).exists()
        )

        # AC 12: staff master data remains editable/deactivatable, deactivation
        # disables a linked login, and historical trainer associations survive.
        trainer.designation = "Senior Trainer"
        self.save_valid(trainer)
        set_staff_active(staff_id=trainer.pk, active=False, actor=manager)
        trainer.refresh_from_db()
        trainer_user.refresh_from_db()
        first_segment.refresh_from_db()
        self.assertEqual(trainer.designation, "Senior Trainer")
        self.assertEqual(trainer.status, Staff.Status.INACTIVE)
        self.assertFalse(trainer_user.is_active)
        self.assertEqual(first_segment.trainer_id, trainer.pk)
        self.assertTrue(
            AuditLog.objects.filter(
                action="STAFF_STATUS_CHANGE",
                object_type="staff.Staff",
                object_id=str(trainer.pk),
            ).exists()
        )

        # The explicit V1 boundary is executable: no staff-attendance model was
        # or screen introduced while implementing student attendance.
        with self.assertRaises(LookupError):
            apps.get_model("attendance", "StaffAttendance")
        self.assertFalse(
            any(
                "staff" in route.lower() and "attendance" in route.lower()
                for route in self.application_routes()
                if not route.startswith("admin/")
            )
        )
        self.assertFalse(
            any(
                "attendance" in field.name.lower()
                for field in Staff._meta.local_fields
            )
        )

        # The aggregated student profile is the hand-off point for reception and
        # management: both courses and their cross-app history render together.
        self.client.force_login(manager)
        profile = self.client.get(student.get_absolute_url())
        self.assertEqual(profile.status_code, 200)
        self.assertContains(profile, weekday_course.name)
        self.assertContains(profile, weekend_course.name)
        self.assertContains(profile, "3.00 hours")
        self.assertContains(profile, "50.00% syllabus")

        duplicate_search = self.client.get(
            reverse("students:student_list"),
            {"q": student.reference_number},
        )
        self.assertEqual(duplicate_search.status_code, 200)
        self.assertContains(duplicate_search, student.student_code)
        student_report = self.client.get(
            reverse("reports:students"),
            {"course": weekend_course.pk},
        )
        self.assertEqual(student_report.status_code, 200)
        self.assertContains(student_report, weekend_enrollment.enrollment_code)
        dashboard = self.client.get(
            reverse("core:dashboard"),
            {"branch": branch.pk},
        )
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.context["active_students"], 1)
        self.assertEqual(dashboard.context["total_outstanding"], Decimal("15000.00"))

        # AC 14's application boundary accepts an explicitly configured LAN
        # host and redirects an anonymous browser to login.  A physical second
        # PC, firewall, stable-IP, and HTTPS check remains an on-site smoke test.
        self.client.logout()
        with self.settings(ALLOWED_HOSTS=["192.0.2.44"]):
            lan_response = self.client.get(
                reverse("core:dashboard"),
                HTTP_HOST="192.0.2.44",
            )
        self.assertEqual(lan_response.status_code, 302)
        self.assertEqual(
            lan_response.headers["Location"],
            f"{reverse('login')}?next={reverse('core:dashboard')}",
        )
