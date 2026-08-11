from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from academics.models import Course
from audit.models import AuditLog
from core.models import Branch
from fees.models import FeeAccount, Payment
from fees.services import create_fee_account
from staff.models import Staff
from students.models import Student, StudentCategory

from .access import BRANCH_SCOPED_GROUPS
from .models import (
    Enrollment,
    ScheduleException,
    ScheduleTemplate,
    ScheduleTemplateRow,
    StudentSchedule,
)
from .services import ExpectedSessionSource, expected_sessions_for_date


MONDAY = date(2026, 8, 3)
TUESDAY = date(2026, 8, 4)
SATURDAY = date(2026, 8, 8)


class EnrollmentFixtureMixin:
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
            "discount_amount": Decimal("2000.00"),
        }
        values.update(overrides)
        return Enrollment.objects.create(**values)

    def make_schedule(self, enrollment, **overrides):
        values = {
            "enrollment": enrollment,
            "day_of_week": 0,
            "start_time": time(10, 0),
            "end_time": time(12, 0),
            "effective_from": MONDAY,
        }
        values.update(overrides)
        return StudentSchedule.objects.create(**values)


class EnrollmentModelTests(EnrollmentFixtureMixin, TestCase):
    def test_code_is_generated_unique_stable_and_collision_safe(self):
        first = self.make_enrollment()
        second = self.make_enrollment(course=self.other_course)
        self.assertRegex(first.enrollment_code, r"^ENR-2026-[2-9A-HJ-NP-Z]{4}$")
        self.assertNotEqual(first.enrollment_code, second.enrollment_code)

        original = first.enrollment_code
        first.notes = "Updated"
        first.save()
        self.assertEqual(first.enrollment_code, original)
        first.enrollment_code = "ENR-2026-ZZZZ"
        with self.assertRaises(ValidationError):
            first.save()

        collision = "ENR-2026-AAAA"
        replacement = "ENR-2026-BBBB"
        Enrollment.objects.create(
            enrollment_code=collision,
            student=self.other_student,
            course=self.course,
            branch=self.other_branch,
        )
        with patch(
            "enrollments.models.generate_enrollment_code",
            side_effect=(collision, replacement),
        ):
            retried = self.make_enrollment(course=self.other_course)
        self.assertEqual(retried.enrollment_code, replacement)

    def test_fee_is_calculated_and_historical_snapshot_is_stable(self):
        enrollment = self.make_enrollment()
        self.assertEqual(enrollment.final_fee, Decimal("10000.00"))

        self.course.default_fee = Decimal("15000.00")
        self.course.save()
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.agreed_fee, Decimal("12000.00"))
        self.assertEqual(enrollment.final_fee, Decimal("10000.00"))

        enrollment.discount_amount = Decimal("3000.00")
        enrollment.save(update_fields=("discount_amount",))
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.final_fee, Decimal("9000.00"))

    def test_fee_and_branch_validation(self):
        enrollment = Enrollment(
            student=self.student,
            course=self.course,
            branch=self.other_branch,
            join_date=MONDAY,
            agreed_fee=Decimal("1000.00"),
            discount_amount=Decimal("1200.00"),
            primary_trainer=self.other_trainer,
        )
        with self.assertRaises(ValidationError) as raised:
            enrollment.full_clean()
        self.assertIn("student", raised.exception.message_dict)
        self.assertIn("discount_amount", raised.exception.message_dict)

        valid = self.make_enrollment()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Enrollment.objects.filter(pk=valid.pk).update(final_fee=Decimal("1"))

    def test_completion_and_certificate_rules(self):
        incomplete = Enrollment(
            student=self.student,
            course=self.course,
            branch=self.branch,
            join_date=MONDAY,
            status=Enrollment.Status.COMPLETED,
        )
        with self.assertRaises(ValidationError) as missing_completion:
            incomplete.full_clean()
        self.assertIn("completion_date", missing_completion.exception.message_dict)

        issued = Enrollment(
            student=self.student,
            course=self.course,
            branch=self.branch,
            join_date=MONDAY,
            completion_date=SATURDAY,
            status=Enrollment.Status.COMPLETED,
            certificate_status=Enrollment.CertificateStatus.ISSUED,
            certificate_number=" cert-001 ",
            certificate_issue_date=MONDAY,
        )
        with self.assertRaises(ValidationError) as issue_error:
            issued.full_clean()
        self.assertIn("certificate_issue_date", issue_error.exception.message_dict)

        issued.certificate_issue_date = SATURDAY
        issued.full_clean()
        issued.save()
        self.assertEqual(issued.certificate_number, "CERT-001")

    def test_schedule_validates_time_date_weekday_and_duplicate_start(self):
        enrollment = self.make_enrollment()
        schedule = StudentSchedule(
            enrollment=enrollment,
            day_of_week=8,
            start_time=time(12, 0),
            end_time=time(10, 0),
            effective_from=SATURDAY,
            effective_until=MONDAY,
        )
        with self.assertRaises(ValidationError) as raised:
            schedule.full_clean()
        self.assertIn("day_of_week", raised.exception.message_dict)
        self.assertIn("end_time", raised.exception.message_dict)
        self.assertIn("effective_until", raised.exception.message_dict)

        self.make_schedule(enrollment)
        duplicate = StudentSchedule(
            enrollment=enrollment,
            day_of_week=0,
            start_time=time(10),
            end_time=time(13),
            effective_from=MONDAY,
        )
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

    def test_exception_requires_correct_source_and_shape(self):
        enrollment = self.make_enrollment()
        schedule = self.make_schedule(enrollment)
        other_enrollment = self.make_enrollment(course=self.other_course)
        other_schedule = self.make_schedule(other_enrollment, start_time=time(14), end_time=time(16))

        wrong_source = ScheduleException(
            enrollment=enrollment,
            source_schedule=other_schedule,
            exception_type=ScheduleException.ExceptionType.CANCELLED,
            original_date=MONDAY,
            reason="Unavailable",
            created_by=self.actor,
        )
        with self.assertRaises(ValidationError) as source_error:
            wrong_source.full_clean()
        self.assertIn("source_schedule", source_error.exception.message_dict)

        malformed_extra = ScheduleException(
            enrollment=enrollment,
            source_schedule=schedule,
            exception_type=ScheduleException.ExceptionType.EXTRA,
            original_date=MONDAY,
            target_date=TUESDAY,
            new_start_time=time(10),
            new_end_time=time(9),
            reason="Extra",
            created_by=self.actor,
        )
        with self.assertRaises(ValidationError) as extra_error:
            malformed_extra.full_clean()
        self.assertIn("source_schedule", extra_error.exception.message_dict)
        self.assertIn("new_end_time", extra_error.exception.message_dict)

    def test_exception_conflicts_and_exact_extra_duplicates_are_rejected(self):
        enrollment = self.make_enrollment()
        schedule = self.make_schedule(enrollment)
        ScheduleException.objects.create(
            enrollment=enrollment,
            source_schedule=schedule,
            exception_type=ScheduleException.ExceptionType.CANCELLED,
            original_date=MONDAY,
            reason="Holiday",
            created_by=self.actor,
        )
        conflict = ScheduleException(
            enrollment=enrollment,
            source_schedule=schedule,
            exception_type=ScheduleException.ExceptionType.RESCHEDULED,
            original_date=MONDAY,
            target_date=TUESDAY,
            new_start_time=time(10),
            new_end_time=time(12),
            reason="Move",
            created_by=self.actor,
        )
        with self.assertRaises(ValidationError):
            conflict.full_clean()

        extra_values = {
            "enrollment": enrollment,
            "exception_type": ScheduleException.ExceptionType.EXTRA,
            "target_date": TUESDAY,
            "new_start_time": time(15),
            "new_end_time": time(17),
            "reason": "Revision",
            "created_by": self.actor,
        }
        ScheduleException.objects.create(**extra_values)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ScheduleException.objects.create(**extra_values)

    def test_template_rows_validate_and_template_is_optional(self):
        enrollment = self.make_enrollment()
        self.assertEqual(enrollment.schedules.count(), 0)
        schedule_template = ScheduleTemplate.objects.create(name="Weekday Morning")
        row = ScheduleTemplateRow(
            template=schedule_template,
            day_of_week=0,
            start_time=time(12),
            end_time=time(10),
        )
        with self.assertRaises(ValidationError):
            row.full_clean()


class ExpectedSessionsServiceTests(EnrollmentFixtureMixin, TestCase):
    def test_weekday_saturday_and_inclusive_effective_ranges(self):
        enrollment = self.make_enrollment()
        weekday_schedules = []
        for weekday in range(5):
            weekday_schedules.append(
                self.make_schedule(
                    enrollment,
                    day_of_week=weekday,
                    effective_from=MONDAY,
                    effective_until=SATURDAY,
                )
            )
        saturday = self.make_schedule(
            enrollment,
            day_of_week=5,
            start_time=time(10),
            end_time=time(17),
            effective_from=MONDAY,
        )

        for offset, schedule in enumerate(weekday_schedules):
            with self.subTest(weekday=offset):
                self.assertEqual(
                    [
                        session.schedule
                        for session in expected_sessions_for_date(
                            MONDAY + timedelta(days=offset)
                        )
                    ],
                    [schedule],
                )
        self.assertEqual(
            [session.schedule for session in expected_sessions_for_date(SATURDAY)],
            [saturday],
        )
        self.assertEqual(
            expected_sessions_for_date(MONDAY - timedelta(days=7)),
            (),
        )
        self.assertEqual(
            expected_sessions_for_date(MONDAY + timedelta(days=7)),
            (),
        )

    def test_multiple_same_day_rows_and_single_source_cancellation(self):
        enrollment = self.make_enrollment()
        morning = self.make_schedule(enrollment)
        afternoon = self.make_schedule(
            enrollment,
            start_time=time(14),
            end_time=time(16),
        )
        ScheduleException.objects.create(
            enrollment=enrollment,
            source_schedule=morning,
            exception_type=ScheduleException.ExceptionType.CANCELLED,
            original_date=MONDAY,
            reason="Morning cancelled",
            created_by=self.actor,
        )

        sessions = expected_sessions_for_date(MONDAY)
        self.assertEqual([session.schedule for session in sessions], [afternoon])

    def test_reschedule_moves_only_source_and_preserves_permanent_rows(self):
        enrollment = self.make_enrollment()
        morning = self.make_schedule(enrollment)
        afternoon = self.make_schedule(
            enrollment,
            start_time=time(14),
            end_time=time(16),
        )
        exception = ScheduleException.objects.create(
            enrollment=enrollment,
            source_schedule=morning,
            exception_type=ScheduleException.ExceptionType.RESCHEDULED,
            original_date=MONDAY,
            target_date=TUESDAY,
            new_start_time=time(11),
            new_end_time=time(13),
            reason="One-day move",
            created_by=self.actor,
        )

        monday_sessions = expected_sessions_for_date(MONDAY)
        tuesday_sessions = expected_sessions_for_date(TUESDAY)

        self.assertEqual([session.schedule for session in monday_sessions], [afternoon])
        self.assertEqual(len(tuesday_sessions), 1)
        self.assertEqual(tuesday_sessions[0].source, ExpectedSessionSource.RESCHEDULED)
        self.assertEqual(tuesday_sessions[0].exception, exception)
        morning.refresh_from_db()
        self.assertEqual(morning.day_of_week, 0)
        self.assertEqual(morning.start_time, time(10))
        self.assertTrue(morning.is_active)
        self.assertEqual(enrollment.schedules.count(), 2)

    def test_same_day_reschedule_replaces_without_doubling(self):
        enrollment = self.make_enrollment()
        schedule = self.make_schedule(enrollment)
        ScheduleException.objects.create(
            enrollment=enrollment,
            source_schedule=schedule,
            exception_type=ScheduleException.ExceptionType.RESCHEDULED,
            original_date=MONDAY,
            target_date=MONDAY,
            new_start_time=time(11),
            new_end_time=time(13),
            reason="Later today",
            created_by=self.actor,
        )
        sessions = expected_sessions_for_date(MONDAY)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].source, ExpectedSessionSource.RESCHEDULED)
        self.assertEqual(sessions[0].start_time, time(11))

    def test_extra_supports_ad_hoc_and_inactive_exception_is_ignored(self):
        enrollment = self.make_enrollment()
        active_extra = ScheduleException.objects.create(
            enrollment=enrollment,
            exception_type=ScheduleException.ExceptionType.EXTRA,
            target_date=TUESDAY,
            new_start_time=time(10),
            new_end_time=time(12),
            reason="Walk-in plan",
            created_by=self.actor,
        )
        inactive_extra = ScheduleException.objects.create(
            enrollment=enrollment,
            exception_type=ScheduleException.ExceptionType.EXTRA,
            target_date=TUESDAY,
            new_start_time=time(15),
            new_end_time=time(16),
            reason="Voided",
            is_active=False,
            created_by=self.actor,
        )

        sessions = expected_sessions_for_date(TUESDAY)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].exception, active_extra)
        self.assertEqual(sessions[0].source, ExpectedSessionSource.EXTRA)
        self.assertNotEqual(sessions[0].exception, inactive_extra)

    def test_current_state_filters_and_advisory_expected_completion(self):
        next_monday = MONDAY + timedelta(days=7)
        active = self.make_enrollment(
            expected_completion_date=SATURDAY,
        )
        self.make_schedule(active)
        inactive_student = Student.objects.create(
            first_name="Inactive",
            phone="9000011111",
            category=self.category,
            branch=self.branch,
            status=Student.Status.INACTIVE,
            joining_date=MONDAY,
        )
        inactive_student_enrollment = self.make_enrollment(
            student=inactive_student,
            course=self.other_course,
        )
        self.make_schedule(inactive_student_enrollment)
        inactive_schedule_enrollment = self.make_enrollment(course=self.other_course)
        self.make_schedule(
            inactive_schedule_enrollment,
            start_time=time(11),
            end_time=time(12),
            is_active=False,
        )
        inactive_course = Course.objects.create(
            course_code="OLD",
            name="Deactivated catalogue course",
            is_active=False,
        )
        historical_course_enrollment = self.make_enrollment(course=inactive_course)
        self.make_schedule(
            historical_course_enrollment,
            start_time=time(11),
            end_time=time(12),
        )
        for index, status in enumerate(
            (
                Enrollment.Status.COMPLETED,
                Enrollment.Status.ON_HOLD,
                Enrollment.Status.DISCONTINUED,
                Enrollment.Status.CANCELLED,
            ),
            start=1,
        ):
            enrollment = self.make_enrollment(
                course=self.other_course,
                status=status,
                completion_date=MONDAY if status == Enrollment.Status.COMPLETED else None,
                notes=str(index),
            )
            self.make_schedule(
                enrollment,
                start_time=time(12 + index),
                end_time=time(13 + index),
            )

        sessions = expected_sessions_for_date(next_monday)
        self.assertEqual(
            [session.enrollment for session in sessions],
            [active, historical_course_enrollment],
        )

    def test_branch_and_operational_user_scopes_intersect(self):
        main_enrollment = self.make_enrollment()
        north_enrollment = self.make_enrollment(
            student=self.other_student,
            branch=self.other_branch,
            primary_trainer=self.other_trainer,
            course=self.other_course,
        )
        self.make_schedule(main_enrollment)
        self.make_schedule(north_enrollment)

        group = Group.objects.create(name="Trainer")
        branch_user = get_user_model().objects.create_user(username="branch-trainer")
        branch_user.groups.add(group)
        Staff.objects.create(
            staff_code="TR-USER",
            user=branch_user,
            first_name="Branch",
            phone="9000099999",
            designation="Trainer",
            joining_date=MONDAY,
            branch=self.branch,
        )
        unlinked = get_user_model().objects.create_user(username="unlinked")
        unlinked.groups.add(group)
        direct = get_user_model().objects.create_user(username="direct")

        self.assertEqual(len(expected_sessions_for_date(MONDAY)), 2)
        self.assertEqual(
            [s.enrollment for s in expected_sessions_for_date(MONDAY, branch=self.branch)],
            [main_enrollment],
        )
        self.assertEqual(
            [s.enrollment for s in expected_sessions_for_date(MONDAY, user=branch_user)],
            [main_enrollment],
        )
        self.assertEqual(
            expected_sessions_for_date(
                MONDAY,
                branch=self.other_branch,
                user=branch_user,
            ),
            (),
        )
        self.assertEqual(expected_sessions_for_date(MONDAY, user=unlinked), ())
        self.assertEqual(len(expected_sessions_for_date(MONDAY, user=direct)), 2)

    def test_invalid_input_is_rejected(self):
        with self.assertRaises(TypeError):
            expected_sessions_for_date("2026-08-03")
        with self.assertRaises(TypeError):
            expected_sessions_for_date(datetime(2026, 8, 3, 10))


class EnrollmentViewTests(EnrollmentFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.enrollment = Enrollment.objects.create(
            student=cls.student,
            course=cls.course,
            branch=cls.branch,
            join_date=MONDAY,
            primary_trainer=cls.trainer,
            agreed_fee=Decimal("12000"),
            discount_amount=Decimal("2000"),
        )
        cls.other_enrollment = Enrollment.objects.create(
            student=cls.other_student,
            course=cls.other_course,
            branch=cls.other_branch,
            join_date=MONDAY,
            primary_trainer=cls.other_trainer,
        )
        cls.user = get_user_model().objects.create_user(
            username="operator",
            password="test-password-123",
        )

    def grant(self, user, *codenames):
        user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="enrollments",
                codename__in=codenames,
            )
        )
        for cache_name in ("_perm_cache", "_user_perm_cache", "_group_perm_cache"):
            user.__dict__.pop(cache_name, None)

    def test_authentication_and_permissions(self):
        list_url = reverse("enrollments:enrollment_list")
        anonymous = self.client.get(list_url)
        self.assertEqual(anonymous.status_code, 302)
        self.assertIn("next=", anonymous.url)

        self.client.force_login(self.user)
        self.assertEqual(self.client.get(list_url).status_code, 403)
        self.grant(self.user, "view_enrollment")
        self.assertEqual(self.client.get(list_url).status_code, 200)

    def test_search_and_filters(self):
        self.grant(self.user, "view_enrollment")
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("enrollments:enrollment_list"),
            {"q": "Anita DCA", "status": "ACTIVE", "branch": self.branch.pk},
        )
        self.assertContains(response, self.enrollment.enrollment_code)
        self.assertNotContains(response, self.other_enrollment.enrollment_code)

    def test_enrollment_register_separates_lifecycle_groups(self):
        on_hold = self.make_enrollment(status=Enrollment.Status.ON_HOLD)
        completed = self.make_enrollment(
            status=Enrollment.Status.COMPLETED,
            completion_date=SATURDAY,
        )
        closed = self.make_enrollment(status=Enrollment.Status.CANCELLED)
        self.grant(self.user, "view_enrollment")
        self.client.force_login(self.user)

        ongoing_page = self.client.get(reverse("enrollments:enrollment_list"))
        on_hold_page = self.client.get(
            reverse("enrollments:enrollment_list"), {"state": "on-hold"}
        )
        completed_page = self.client.get(
            reverse("enrollments:enrollment_list"), {"state": "completed"}
        )
        closed_page = self.client.get(
            reverse("enrollments:enrollment_list"), {"state": "closed"}
        )

        self.assertContains(ongoing_page, self.enrollment.enrollment_code)
        self.assertNotContains(ongoing_page, on_hold.enrollment_code)
        self.assertContains(on_hold_page, on_hold.enrollment_code)
        self.assertContains(completed_page, completed.enrollment_code)
        self.assertContains(closed_page, closed.enrollment_code)

    def test_create_flow_searches_students_in_pages_and_loads_one_choice(self):
        for index in range(21):
            Student.objects.create(
                first_name=f"Searchable {index:02d}",
                phone=f"910000{index:04d}",
                category=self.category,
                branch=self.branch,
                joining_date=MONDAY,
            )
        self.grant(self.user, "add_enrollment")
        self.client.force_login(self.user)

        search_page = self.client.get(reverse("enrollments:enrollment_create"))
        selected_page = self.client.get(
            reverse("enrollments:enrollment_create"),
            {"student": self.student.pk},
        )

        self.assertEqual(search_page.status_code, 200)
        self.assertTemplateUsed(
            search_page,
            "enrollments/enrollment_student_select.html",
        )
        self.assertEqual(len(search_page.context["students"]), 20)
        self.assertGreater(search_page.context["student_page"].paginator.count, 20)
        self.assertEqual(
            list(selected_page.context["form"].fields["student"].queryset),
            [self.student],
        )

    def test_operational_branch_scope_and_form_tampering(self):
        group = Group.objects.create(name="Receptionist")
        self.user.groups.add(group)
        Staff.objects.create(
            staff_code="OP-01",
            user=self.user,
            first_name="Operator",
            phone="9000077777",
            designation="Receptionist",
            joining_date=MONDAY,
            branch=self.branch,
        )
        self.grant(
            self.user,
            "view_enrollment",
            "add_enrollment",
            "change_enrollment",
        )
        self.client.force_login(self.user)

        list_response = self.client.get(reverse("enrollments:enrollment_list"))
        cross_detail = self.client.get(self.other_enrollment.get_absolute_url())
        tampered = self.client.post(
            reverse("enrollments:enrollment_create"),
            {
                "student": self.other_student.pk,
                "course": self.course.pk,
                "branch": self.other_branch.pk,
                "join_date": MONDAY.isoformat(),
                "status": Enrollment.Status.ACTIVE,
                "agreed_fee": "1000",
                "discount_amount": "0",
                "certificate_status": Enrollment.CertificateStatus.NOT_REQUESTED,
            },
        )

        self.assertContains(list_response, self.enrollment.enrollment_code)
        self.assertNotContains(list_response, self.other_enrollment.enrollment_code)
        self.assertEqual(cross_detail.status_code, 404)
        self.assertEqual(tampered.status_code, 200)
        self.assertIn("student", tampered.context["form"].errors)
        self.assertIn("branch", tampered.context["form"].errors)

    def test_enrollment_create_update_and_status_are_audited(self):
        self.grant(
            self.user,
            "view_enrollment",
            "add_enrollment",
            "change_enrollment",
        )
        self.client.force_login(self.user)
        create_response = self.client.post(
            reverse("enrollments:enrollment_create"),
            {
                "student": self.student.pk,
                "course": self.other_course.pk,
                "branch": self.branch.pk,
                "join_date": MONDAY.isoformat(),
                "primary_trainer": self.trainer.pk,
                "status": Enrollment.Status.ACTIVE,
                "agreed_fee": "8000",
                "discount_amount": "500",
                "certificate_status": Enrollment.CertificateStatus.NOT_REQUESTED,
            },
        )
        created = Enrollment.objects.get(course=self.other_course, student=self.student)
        self.assertRedirects(create_response, created.get_absolute_url())
        self.assertEqual(created.final_fee, Decimal("7500"))
        account = FeeAccount.objects.get(enrollment=created)
        self.assertEqual(account.final_fee, Decimal("7500"))

        update_response = self.client.post(
            reverse("enrollments:enrollment_update", args=(created.pk,)),
            {
                "student": self.student.pk,
                "course": self.other_course.pk,
                "branch": self.branch.pk,
                "join_date": MONDAY.isoformat(),
                "primary_trainer": self.trainer.pk,
                "status": Enrollment.Status.ACTIVE,
                "agreed_fee": "8000",
                "discount_amount": "1000",
                "certificate_status": Enrollment.CertificateStatus.NOT_REQUESTED,
                "notes": "Updated",
            },
        )
        self.assertRedirects(update_response, created.get_absolute_url())
        account.refresh_from_db()
        self.assertEqual(account.discount_amount, Decimal("1000"))
        self.assertEqual(account.final_fee, Decimal("7000"))

        status_response = self.client.post(
            reverse("enrollments:enrollment_status", args=(created.pk,)),
            {"status": Enrollment.Status.COMPLETED, "completion_date": SATURDAY},
        )
        self.assertRedirects(status_response, created.get_absolute_url())
        created.refresh_from_db()
        self.assertEqual(created.status, Enrollment.Status.COMPLETED)
        self.assertTrue(
            {
                "ENROLLMENT_CREATE",
                "ENROLLMENT_UPDATE",
                "ENROLLMENT_STATUS",
                "FEE_ACCOUNT_CREATE",
                "FEE_TERMS_UPDATE",
            }.issubset(
                set(AuditLog.objects.values_list("action", flat=True))
            )
        )

    def test_enrollment_form_freezes_fee_terms_after_receipt_issue(self):
        self.grant(self.user, "view_enrollment", "change_enrollment")
        account = create_fee_account(self.enrollment, actor=self.user)
        Payment.objects.create(
            fee_account=account,
            payment_date=MONDAY,
            amount=Decimal("500.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=self.user,
        )
        original_discount = self.enrollment.discount_amount
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("enrollments:enrollment_update", args=(self.enrollment.pk,)),
            {
                "student": self.student.pk,
                "course": self.course.pk,
                "branch": self.branch.pk,
                "join_date": MONDAY.isoformat(),
                "primary_trainer": self.trainer.pk,
                "status": Enrollment.Status.ACTIVE,
                "agreed_fee": "12000",
                "discount_amount": "2500",
                "certificate_status": Enrollment.CertificateStatus.NOT_REQUESTED,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("agreed_fee", response.context["form"].errors)
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.discount_amount, original_discount)

    def test_nested_schedule_and_exception_workflows_are_scoped_and_audited(self):
        self.grant(
            self.user,
            "view_enrollment",
            "add_studentschedule",
            "change_studentschedule",
            "add_scheduleexception",
            "change_scheduleexception",
        )
        self.client.force_login(self.user)
        schedule_response = self.client.post(
            reverse("enrollments:schedule_create", args=(self.enrollment.pk,)),
            {
                "day_of_week": 0,
                "start_time": "10:00",
                "end_time": "12:00",
                "effective_from": MONDAY,
                "is_active": "on",
                "notes": "Morning",
            },
        )
        schedule = self.enrollment.schedules.get()
        self.assertRedirects(schedule_response, self.enrollment.get_absolute_url())

        exception_response = self.client.post(
            reverse("enrollments:exception_create", args=(self.enrollment.pk,)),
            {
                "exception_type": ScheduleException.ExceptionType.CANCELLED,
                "source_schedule": schedule.pk,
                "original_date": MONDAY,
                "reason": "Holiday",
            },
        )
        exception = self.enrollment.schedule_exceptions.get()
        self.assertRedirects(exception_response, self.enrollment.get_absolute_url())

        void_response = self.client.post(
            reverse("enrollments:exception_status", args=(exception.pk,)),
            {"action": "deactivate"},
        )
        self.assertRedirects(void_response, self.enrollment.get_absolute_url())
        exception.refresh_from_db()
        self.assertFalse(exception.is_active)
        self.assertEqual(len(expected_sessions_for_date(MONDAY)), 1)

        actions = set(AuditLog.objects.values_list("action", flat=True))
        self.assertTrue(
            {"SCHEDULE_CREATE", "EXCEPTION_CREATE", "EXCEPTION_STATUS"}.issubset(
                actions
            )
        )

        cross_schedule = self.client.post(
            reverse("enrollments:schedule_create", args=(self.other_enrollment.pk,)),
            {
                "day_of_week": 0,
                "start_time": "10:00",
                "end_time": "12:00",
                "effective_from": MONDAY,
            },
        )
        # Direct-permission users are deliberately global.
        self.assertEqual(cross_schedule.status_code, 302)

    def test_expected_page_uses_service(self):
        self.make_schedule(self.enrollment)
        self.grant(self.user, "view_enrollment")
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("enrollments:expected_today"),
            {"date": MONDAY.isoformat(), "branch": self.branch.pk},
        )
        self.assertContains(response, self.enrollment.enrollment_code)
        self.assertContains(response, "10:00-12:00")
        self.assertEqual(response.context["session_count"], 1)
        self.assertEqual(response.context["enrollment_count"], 1)
        self.assertEqual(response.context["student_count"], 1)

    def test_schedule_forecast_paginates_without_losing_totals(self):
        enrollments = [self.enrollment]
        enrollments.extend(self.make_enrollment() for _index in range(25))
        for enrollment in enrollments:
            self.make_schedule(enrollment)
        self.grant(self.user, "view_enrollment")
        self.client.force_login(self.user)
        parameters = {"date": MONDAY.isoformat(), "branch": self.branch.pk}

        first_page = self.client.get(
            reverse("enrollments:expected_today"),
            parameters,
        )
        second_page = self.client.get(
            reverse("enrollments:expected_today"),
            {**parameters, "page": 2},
        )

        self.assertEqual(first_page.context["session_count"], 26)
        self.assertEqual(first_page.context["enrollment_count"], 26)
        self.assertEqual(first_page.context["student_count"], 1)
        self.assertEqual(len(first_page.context["sessions"]), 25)
        self.assertEqual(len(second_page.context["sessions"]), 1)

    def test_template_application_copies_rows_and_is_audited(self):
        schedule_template = ScheduleTemplate.objects.create(name="Saturday Full Day")
        row = ScheduleTemplateRow.objects.create(
            template=schedule_template,
            day_of_week=5,
            start_time=time(10),
            end_time=time(17),
        )
        self.grant(self.user, "view_enrollment", "add_studentschedule")
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("enrollments:template_apply", args=(self.enrollment.pk,)),
            {
                "template": schedule_template.pk,
                "effective_from": MONDAY,
            },
        )
        self.assertRedirects(response, self.enrollment.get_absolute_url())
        copied = self.enrollment.schedules.get()
        self.assertEqual(copied.day_of_week, 5)
        self.assertEqual(copied.start_time, time(10))

        row.start_time = time(9)
        row.save()
        copied.refresh_from_db()
        self.assertEqual(copied.start_time, time(10))
        self.assertTrue(
            AuditLog.objects.filter(
                action="SCHEDULE_CREATE",
                object_id=str(copied.pk),
            ).exists()
        )

    def test_no_hard_delete_routes_exist(self):
        for name in (
            "enrollment_delete",
            "schedule_delete",
            "exception_delete",
            "template_delete",
        ):
            with self.subTest(name=name), self.assertRaises(NoReverseMatch):
                reverse(f"enrollments:{name}", args=(self.enrollment.pk,))
