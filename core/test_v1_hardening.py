from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import Course, CourseModule, CourseTopic
from attendance.models import (
    AttendanceHistoryImmutableError,
    AttendanceRecord,
    AttendanceRecordDeletionError,
    AttendanceSegment,
    AttendanceTopic,
)
from attendance.services import correct_segment
from audit.models import AuditLog
from core.models import Branch
from enrollments.admin import ScheduleExceptionAdmin, StudentScheduleAdmin
from enrollments.models import Enrollment, ScheduleException, StudentSchedule
from fees.models import FeeAccount, FinancialRecordImmutableError, Payment
from staff.admin import StaffAdmin
from staff.models import Staff
from staff.services import set_staff_active
from students.admin import StudentAdmin
from students.models import Student, StudentCategory


class OperationalUrlProtectionTests(TestCase):
    """Keep every non-report V1 endpoint behind authentication and permissions."""

    ROUTES = (
        ("get", "students:student_list", (), {}),
        ("get", "students:student_create", (), {}),
        ("get", "students:category_list", (), {}),
        ("get", "students:category_create", (), {}),
        ("get", "students:category_update", (999,), {}),
        ("post", "students:category_toggle_status", (999,), {}),
        ("get", "students:student_detail", (999,), {}),
        ("get", "students:student_update", (999,), {}),
        ("post", "students:student_toggle_status", (999,), {}),
        ("get", "staff:staff_list", (), {}),
        ("get", "staff:staff_create", (), {}),
        ("get", "staff:staff_detail", (999,), {}),
        ("get", "staff:staff_update", (999,), {}),
        ("post", "staff:staff_toggle_status", (999,), {}),
        ("get", "academics:course_list", (), {}),
        ("get", "academics:course_create", (), {}),
        ("get", "academics:course_detail", (999,), {}),
        ("get", "academics:course_update", (999,), {}),
        ("post", "academics:course_toggle_status", (999,), {}),
        ("get", "academics:module_create", (999,), {}),
        ("get", "academics:module_update", (999, 999), {}),
        ("post", "academics:module_toggle_status", (999, 999), {}),
        ("get", "academics:topic_create", (999, 999), {}),
        ("get", "academics:topic_update", (999, 999, 999), {}),
        ("post", "academics:topic_toggle_status", (999, 999, 999), {}),
        ("get", "enrollments:enrollment_list", (), {}),
        ("get", "enrollments:enrollment_create", (), {}),
        ("get", "enrollments:expected_today", (), {}),
        ("get", "enrollments:template_list", (), {}),
        ("get", "enrollments:template_create", (), {}),
        ("get", "enrollments:template_update", (999,), {}),
        ("post", "enrollments:template_status", (999,), {}),
        ("get", "enrollments:template_row_create", (999,), {}),
        ("get", "enrollments:template_row_update", (999,), {}),
        ("post", "enrollments:template_row_status", (999,), {}),
        ("get", "enrollments:schedule_create", (999,), {}),
        ("get", "enrollments:exception_create", (999,), {}),
        ("get", "enrollments:template_apply", (999,), {}),
        ("get", "enrollments:schedule_update", (999,), {}),
        ("post", "enrollments:schedule_status", (999,), {}),
        ("get", "enrollments:exception_update", (999,), {}),
        ("post", "enrollments:exception_status", (999,), {}),
        ("get", "enrollments:enrollment_detail", (999,), {}),
        ("get", "enrollments:enrollment_update", (999,), {}),
        ("post", "enrollments:enrollment_status", (999,), {}),
        ("get", "attendance:attendance_today", (), {}),
        ("get", "attendance:attendance_history", (), {}),
        ("get", "attendance:attendance_detail", (999,), {}),
        ("get", "attendance:attendance_correct", (999,), {}),
        ("get", "attendance:attendance_segment_correct", (999,), {}),
        ("post", "attendance:attendance_topic_add", (999,), {}),
        ("post", "attendance:attendance_check_in", (999,), {}),
        ("post", "attendance:attendance_mark_status", (999,), {}),
        ("post", "attendance:attendance_check_out", (999,), {}),
        ("get", "progress:progress_list", (), {}),
        ("get", "progress:progress_detail", (999,), {}),
        ("get", "progress:completion_review", (999,), {}),
        ("post", "progress:topic_update", (999, 999), {}),
        ("get", "fees:account_list", (), {}),
        ("get", "fees:collect", (), {}),
        ("get", "fees:outstanding", (), {}),
        ("get", "fees:collection_report", (), {}),
        ("get", "fees:payment_list", (), {}),
        ("get", "fees:payment_receipt", (999,), {}),
        ("get", "fees:payment_void", (999,), {}),
        ("get", "fees:payment_create", (999,), {}),
        ("get", "fees:installment_plan", (999,), {}),
        ("get", "fees:account_detail", (999,), {}),
        ("get", "audit:audit_list", (), {}),
        ("get", "audit:audit_detail", (999,), {}),
    )

    @classmethod
    def setUpTestData(cls):
        cls.unprivileged = get_user_model().objects.create_user(
            username="hardening-unprivileged",
            password="safe-pass-123",
        )

    def test_anonymous_and_unprivileged_access_is_denied_for_every_route(self):
        for method, name, args, data in self.ROUTES:
            url = reverse(name, args=args)
            with self.subTest(state="anonymous", route=name):
                response = getattr(self.client, method)(url, data)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("login"), response.url)

        self.client.force_login(self.unprivileged)
        for method, name, args, data in self.ROUTES:
            url = reverse(name, args=args)
            with self.subTest(state="unprivileged", route=name):
                response = getattr(self.client, method)(url, data)
                self.assertEqual(response.status_code, 403)


class HardeningFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.main = Branch.objects.create(branch_code="MAIN", branch_name="Main")
        cls.north = Branch.objects.create(branch_code="NORTH", branch_name="North")
        cls.category = StudentCategory.objects.create(name="Hardening")
        cls.course = Course.objects.create(
            course_code="SEC",
            name="Security Basics",
            default_fee=Decimal("1000.00"),
        )
        cls.module = CourseModule.objects.create(
            course=cls.course,
            title="Controls",
            sequence=1,
        )
        cls.topic = CourseTopic.objects.create(
            module=cls.module,
            title="Authorization",
            sequence=1,
        )
        cls.main_student = Student.objects.create(
            first_name="Main Learner",
            phone="9876500101",
            category=cls.category,
            branch=cls.main,
        )
        cls.north_student = Student.objects.create(
            first_name="North Learner",
            phone="9876500102",
            category=cls.category,
            branch=cls.north,
        )
        cls.main_enrollment = Enrollment.objects.create(
            student=cls.main_student,
            course=cls.course,
            branch=cls.main,
            agreed_fee=Decimal("1000.00"),
        )
        cls.north_enrollment = Enrollment.objects.create(
            student=cls.north_student,
            course=cls.course,
            branch=cls.north,
            agreed_fee=Decimal("1000.00"),
        )


class AttendanceHistoryHardeningTests(HardeningFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.actor = get_user_model().objects.create_user(
            username="attendance-corrector",
            password="safe-pass-123",
        )
        cls.actor.groups.add(Group.objects.create(name="Branch Administrator"))
        cls.actor.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="attendance",
                codename__in=(
                    "view_attendancerecord",
                    "change_attendancerecord",
                    "change_attendancesegment",
                ),
            )
        )
        Staff.objects.create(
            staff_code="SEC-MAIN",
            user=cls.actor,
            first_name="Attendance",
            phone="9876500103",
            designation="Manager",
            joining_date=timezone.localdate(),
            branch=cls.main,
        )
        start = timezone.now() - timedelta(hours=2)
        cls.record = AttendanceRecord.objects.create(
            enrollment=cls.main_enrollment,
            date=timezone.localdate(start),
            status=AttendanceRecord.Status.PRESENT,
            source=AttendanceRecord.Source.WALK_IN,
        )
        cls.segment = AttendanceSegment.objects.create(
            attendance_record=cls.record,
            check_in=start,
            check_out=start + timedelta(hours=1),
        )
        cls.coverage = AttendanceTopic.objects.create(
            attendance_record=cls.record,
            topic=cls.topic,
        )

    def test_direct_rewrites_and_deletes_of_all_attendance_history_are_blocked(self):
        self.record.notes = "silent rewrite"
        self.segment.notes = "silent rewrite"
        self.coverage.notes = "silent rewrite"
        for instance in (self.record, self.segment, self.coverage):
            with self.subTest(instance=type(instance).__name__, operation="save"):
                with self.assertRaises(AttendanceHistoryImmutableError):
                    instance.save()
            with self.subTest(instance=type(instance).__name__, operation="delete"):
                with self.assertRaises(AttendanceRecordDeletionError):
                    instance.delete()

        for model, pk in (
            (AttendanceRecord, self.record.pk),
            (AttendanceSegment, self.segment.pk),
            (AttendanceTopic, self.coverage.pk),
        ):
            with self.subTest(model=model.__name__, operation="query-update"):
                with self.assertRaises(AttendanceHistoryImmutableError):
                    model.objects.filter(pk=pk).update(notes="silent rewrite")
            with self.subTest(model=model.__name__, operation="query-delete"):
                with self.assertRaises(AttendanceRecordDeletionError):
                    model.objects.filter(pk=pk).delete()

    def test_segment_time_correction_requires_reason_and_is_audited(self):
        original = self.segment.check_in
        corrected = original + timedelta(minutes=5)
        if timezone.localdate(corrected) != self.record.date:
            corrected = original - timedelta(minutes=5)

        with self.assertRaises(ValidationError):
            correct_segment(
                self.segment,
                actor=self.actor,
                reason="",
                check_in=corrected,
                check_out=self.segment.check_out,
            )
        self.segment.refresh_from_db()
        self.assertEqual(self.segment.check_in, original)

        updated = correct_segment(
            self.segment,
            actor=self.actor,
            reason="Register entry was five minutes early",
            check_in=corrected,
            check_out=self.segment.check_out,
        )
        event = AuditLog.objects.get(
            action="ATTENDANCE_SEGMENT_CORRECTION",
            object_type="attendance.AttendanceSegment",
            object_id=str(self.segment.pk),
        )
        self.assertEqual(updated.check_in, corrected)
        self.assertEqual(event.user, self.actor)
        self.assertEqual(event.before_data["check_in"], original.isoformat())
        self.assertEqual(event.after_data["check_in"], corrected.isoformat())
        self.assertIn("five minutes early", event.description)

    def test_segment_correction_url_is_branch_scoped(self):
        start = timezone.now() - timedelta(hours=2)
        north_record = AttendanceRecord.objects.create(
            enrollment=self.north_enrollment,
            date=timezone.localdate(start),
            status=AttendanceRecord.Status.PRESENT,
            source=AttendanceRecord.Source.WALK_IN,
        )
        north_segment = AttendanceSegment.objects.create(
            attendance_record=north_record,
            check_in=start,
        )
        self.client.force_login(self.actor)

        own = self.client.get(
            reverse("attendance:attendance_segment_correct", args=(self.segment.pk,))
        )
        other = self.client.get(
            reverse("attendance:attendance_segment_correct", args=(north_segment.pk,))
        )

        self.assertEqual(own.status_code, 200)
        self.assertEqual(other.status_code, 404)


class RoleAndAccountHardeningTests(HardeningFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.branch_group = Group.objects.create(name="Branch Administrator")
        cls.actor = get_user_model().objects.create_user(
            username="branch-account-manager",
            password="safe-pass-123",
        )
        cls.actor.groups.add(cls.branch_group)
        cls.actor.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="staff",
                codename__in=("add_staff", "change_staff", "view_staff"),
            ),
            Permission.objects.get(
                content_type__app_label="auth",
                codename="change_user",
            ),
        )
        Staff.objects.create(
            staff_code="BR-ACCOUNT",
            user=cls.actor,
            first_name="Branch",
            phone="9876500104",
            designation="Manager",
            joining_date=timezone.localdate(),
            branch=cls.main,
        )

    def test_branch_operator_cannot_link_or_disable_protected_login(self):
        protected = get_user_model().objects.create_superuser(
            username="protected-root",
            password="safe-pass-123",
            email="root@example.com",
        )
        self.client.force_login(self.actor)
        create_response = self.client.get(reverse("staff:staff_create"))
        self.assertNotIn(
            protected.pk,
            create_response.context["form"].fields["user"].queryset.values_list(
                "pk", flat=True
            ),
        )

        target = Staff.objects.create(
            staff_code="PROTECTED",
            user=protected,
            first_name="Protected",
            phone="9876500105",
            designation="Administrator",
            joining_date=timezone.localdate(),
            branch=self.main,
        )
        with self.assertRaises(PermissionDenied):
            set_staff_active(
                staff_id=target.pk,
                active=False,
                actor=self.actor,
            )
        protected.refresh_from_db()
        self.assertTrue(protected.is_active)

    def test_bootstrap_removes_stale_permissions_from_builtin_roles(self):
        call_command("bootstrap_institute", verbosity=0)
        trainer = Group.objects.get(name="Trainer")
        rogue = Permission.objects.get(
            content_type__app_label="fees",
            codename="view_payment",
        )
        trainer.permissions.add(rogue)

        call_command("bootstrap_institute", verbosity=0)

        self.assertFalse(trainer.permissions.filter(pk=rogue.pk).exists())


class AdminAndRequestHardeningTests(HardeningFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.group = Group.objects.create(name="Branch Administrator")
        cls.actor = get_user_model().objects.create_user(
            username="main-scope-admin",
            password="safe-pass-123",
            is_staff=True,
        )
        cls.actor.groups.add(cls.group)
        Staff.objects.create(
            staff_code="ADMIN-MAIN",
            user=cls.actor,
            first_name="Main",
            phone="9876500106",
            designation="Administrator",
            joining_date=timezone.localdate(),
            branch=cls.main,
        )
        cls.main_schedule = StudentSchedule.objects.create(
            enrollment=cls.main_enrollment,
            day_of_week=0,
            start_time=time(9),
            end_time=time(10),
        )
        cls.north_schedule = StudentSchedule.objects.create(
            enrollment=cls.north_enrollment,
            day_of_week=0,
            start_time=time(11),
            end_time=time(12),
        )

    def test_schedule_exception_admin_source_choices_are_branch_scoped(self):
        request = RequestFactory().get("/admin/enrollments/scheduleexception/add/")
        request.user = self.actor
        model_admin = ScheduleExceptionAdmin(ScheduleException, admin.site)
        db_field = ScheduleException._meta.get_field("source_schedule")

        formfield = model_admin.formfield_for_foreignkey(db_field, request)

        self.assertEqual(list(formfield.queryset), [self.main_schedule])

    def test_important_admin_edits_append_audit_events(self):
        request = RequestFactory().post("/admin/")
        request.user = self.actor

        self.main_student.notes = "Verified in admin"
        StudentAdmin(Student, admin.site).save_model(
            request,
            self.main_student,
            form=None,
            change=True,
        )
        staff_member = self.actor.staff_profile
        staff_member.specialization = "Security"
        StaffAdmin(Staff, admin.site).save_model(
            request,
            staff_member,
            form=None,
            change=True,
        )
        self.main_schedule.notes = "Adjusted in admin"
        StudentScheduleAdmin(StudentSchedule, admin.site).save_model(
            request,
            self.main_schedule,
            form=None,
            change=True,
        )

        self.assertTrue(
            AuditLog.objects.filter(
                action="STUDENT_UPDATE",
                object_id=str(self.main_student.pk),
                user=self.actor,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="STAFF_UPDATE",
                object_id=str(staff_member.pk),
                user=self.actor,
            ).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action="SCHEDULE_UPDATE",
                object_id=str(self.main_schedule.pk),
                user=self.actor,
            ).exists()
        )

    def test_mutation_endpoints_are_post_only_and_csrf_protected(self):
        self.actor.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="students",
                codename="change_student",
            )
        )
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.actor)
        url = reverse(
            "students:student_toggle_status",
            args=(self.main_student.pk,),
        )

        self.assertEqual(csrf_client.get(url).status_code, 405)
        self.assertEqual(
            csrf_client.post(url, {"action": "deactivate"}).status_code,
            403,
        )
        self.main_student.refresh_from_db()
        self.assertEqual(self.main_student.status, Student.Status.ACTIVE)
        self.assertEqual(csrf_client.get(reverse("logout")).status_code, 405)
        self.assertEqual(csrf_client.post(reverse("logout")).status_code, 403)


class PaymentMetadataImmutabilityTests(HardeningFixtureMixin, TestCase):
    def test_issued_payment_creation_timestamp_cannot_be_rewritten(self):
        receiver = get_user_model().objects.create_user(
            username="payment-receiver",
            password="safe-pass-123",
        )
        account = FeeAccount.objects.create(
            enrollment=self.main_enrollment,
            agreed_fee=Decimal("1000.00"),
            discount_amount=Decimal("0.00"),
            final_fee=Decimal("1000.00"),
        )
        payment = Payment.objects.create(
            fee_account=account,
            payment_date=timezone.localdate(),
            amount=Decimal("100.00"),
            payment_mode=Payment.Mode.CASH,
            received_by=receiver,
        )
        payment.created_at -= timedelta(days=1)

        with self.assertRaises(FinancialRecordImmutableError):
            payment.save(update_fields=("created_at",))
