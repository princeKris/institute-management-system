from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import Course, CourseModule, CourseTopic
from attendance.models import AttendanceRecord
from enrollments.models import Enrollment
from fees.models import FeeAccount
from progress.models import EnrollmentTopicProgress
from staff.models import Staff
from students.models import Student, StudentCategory

from .models import Branch


class V1AdminBranchIsolationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.main = Branch.objects.create(
            branch_code="MAIN", branch_name="Main Centre"
        )
        cls.north = Branch.objects.create(
            branch_code="NORTH", branch_name="North Centre"
        )
        category = StudentCategory.objects.create(name="Job Seeker")
        course = Course.objects.create(
            course_code="PY",
            name="Python Programming",
            default_fee=Decimal("1000.00"),
        )
        module = CourseModule.objects.create(
            course=course, title="Python basics", sequence=1
        )
        topic = CourseTopic.objects.create(
            module=module, title="Variables", sequence=1
        )
        main_student = Student.objects.create(
            first_name="Visible Learner",
            phone="9876500001",
            category=category,
            branch=cls.main,
        )
        north_student = Student.objects.create(
            first_name="Hidden Learner",
            phone="9876500002",
            category=category,
            branch=cls.north,
        )
        cls.main_enrollment = Enrollment.objects.create(
            student=main_student,
            course=course,
            branch=cls.main,
            agreed_fee=Decimal("1000.00"),
        )
        cls.north_enrollment = Enrollment.objects.create(
            student=north_student,
            course=course,
            branch=cls.north,
            agreed_fee=Decimal("1000.00"),
        )
        for enrollment in (cls.main_enrollment, cls.north_enrollment):
            AttendanceRecord.objects.create(
                enrollment=enrollment,
                date=timezone.localdate(),
                status=AttendanceRecord.Status.ABSENT,
                source=AttendanceRecord.Source.WALK_IN,
            )
            EnrollmentTopicProgress.objects.create(
                enrollment=enrollment,
                topic=topic,
            )
            FeeAccount.objects.create(
                enrollment=enrollment,
                agreed_fee=enrollment.agreed_fee,
                discount_amount=enrollment.discount_amount,
                final_fee=enrollment.final_fee,
            )

        cls.user = get_user_model().objects.create_user(
            username="main-admin",
            password="safe-pass-123",
            is_staff=True,
        )
        cls.user.groups.add(Group.objects.create(name="Branch Administrator"))
        cls.user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label__in=(
                    "enrollments",
                    "attendance",
                    "progress",
                    "fees",
                ),
                codename__in=(
                    "view_enrollment",
                    "add_enrollment",
                    "view_attendancerecord",
                    "view_enrollmenttopicprogress",
                    "view_feeaccount",
                ),
            )
        )
        Staff.objects.create(
            staff_code="ADM-MAIN",
            user=cls.user,
            first_name="Main Manager",
            phone="9876500003",
            designation="Manager",
            joining_date=timezone.localdate(),
            branch=cls.main,
        )

    def setUp(self):
        self.client.force_login(self.user)

    def test_enrollment_derived_admin_lists_do_not_leak_other_branch(self):
        urls = (
            "admin:enrollments_enrollment_changelist",
            "admin:attendance_attendancerecord_changelist",
            "admin:progress_enrollmenttopicprogress_changelist",
            "admin:fees_feeaccount_changelist",
        )
        for url_name in urls:
            with self.subTest(url_name=url_name):
                response = self.client.get(reverse(url_name))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Visible Learner")
                self.assertNotContains(response, "Hidden Learner")

    def test_enrollment_admin_add_form_limits_student_and_branch_choices(self):
        response = self.client.get(reverse("admin:enrollments_enrollment_add"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Visible Learner")
        self.assertNotContains(response, "Hidden Learner")
        self.assertContains(response, "Main Centre")
        self.assertNotContains(response, "North Centre")


class V1RoleBaselineTests(TestCase):
    def test_bootstrap_enforces_finance_and_progress_separation(self):
        call_command("bootstrap_institute", verbosity=0)
        trainer = Group.objects.get(name="Trainer")
        accountant = Group.objects.get(name="Accountant")
        trainer_permissions = set(
            trainer.permissions.values_list(
                "content_type__app_label", "codename"
            )
        )
        accountant_permissions = set(
            accountant.permissions.values_list(
                "content_type__app_label", "codename"
            )
        )

        self.assertIn(
            ("progress", "change_enrollmenttopicprogress"),
            trainer_permissions,
        )
        self.assertFalse(any(app_label == "fees" for app_label, _ in trainer_permissions))
        self.assertIn(("fees", "add_payment"), accountant_permissions)
        self.assertIn(("fees", "void_payment"), accountant_permissions)
        self.assertFalse(
            any(
                app_label == "progress" and codename.startswith(("add_", "change_"))
                for app_label, codename in accountant_permissions
            )
        )
