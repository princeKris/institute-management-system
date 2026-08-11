from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from staff.models import Staff
from students.models import Student, StudentCategory

from .access_roles import BRANCH_RESTRICTED_GROUP
from .management.commands.bootstrap_institute import CATEGORY_NAMES, GROUP_RULES
from .models import Branch


class BranchTests(TestCase):
    def test_code_is_normalized(self):
        branch = Branch.objects.create(branch_code=" main ", branch_name="Main Centre")
        self.assertEqual(branch.branch_code, "MAIN")

    def test_code_is_unique(self):
        Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Branch.objects.create(branch_code="main", branch_name="Duplicate")


class BootstrapCommandTests(TestCase):
    def test_command_is_idempotent(self):
        output = StringIO()
        call_command(
            "bootstrap_institute",
            branch_code="MAIN",
            branch_name="Main Centre",
            stdout=output,
        )
        call_command(
            "bootstrap_institute",
            branch_code="MAIN",
            branch_name="Main Centre",
            stdout=output,
        )

        self.assertEqual(StudentCategory.objects.filter(name__in=CATEGORY_NAMES).count(), 6)
        self.assertEqual(
            Group.objects.filter(name__in=GROUP_RULES).count(),
            len(GROUP_RULES),
        )
        self.assertFalse(
            Group.objects.get(name=BRANCH_RESTRICTED_GROUP).permissions.exists()
        )
        self.assertEqual(Branch.objects.count(), 1)


class DashboardTests(TestCase):
    def test_login_page_is_visible_and_redirects_authenticated_users(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sign in to continue")

        user = User.objects.create_user(username="signed-in", password="safe-pass-123")
        self.client.force_login(user)
        response = self.client.get(reverse("login"))
        self.assertRedirects(response, reverse("core:dashboard"))

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("core:dashboard"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")

    def test_logged_in_user_can_view_dashboard(self):
        user = User.objects.create_user(username="manager", password="safe-pass-123")
        self.client.force_login(user)
        response = self.client.get(reverse("core:dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_logout_is_post_only(self):
        user = User.objects.create_user(username="manager", password="safe-pass-123")
        self.client.force_login(user)

        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        response = self.client.post(reverse("logout"))

        self.assertRedirects(response, reverse("login"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_operational_user_dashboard_counts_are_branch_scoped(self):
        main = Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        north = Branch.objects.create(branch_code="NORTH", branch_name="North Centre")
        category = StudentCategory.objects.create(name="College Student")
        Student.objects.create(
            first_name="Asha",
            phone="9876543210",
            category=category,
            branch=main,
        )
        Student.objects.create(
            first_name="Ravi",
            phone="9876543211",
            category=category,
            branch=north,
        )
        user = User.objects.create_user(username="reception", password="safe-pass-123")
        user.groups.add(Group.objects.create(name="Receptionist"))
        Staff.objects.create(
            staff_code="REC-1",
            user=user,
            first_name="Reception",
            phone="9876543212",
            designation="Receptionist",
            joining_date=timezone.localdate(),
            branch=main,
        )
        Staff.objects.create(
            staff_code="TRN-2",
            first_name="North Trainer",
            phone="9876543213",
            designation="Trainer",
            joining_date=timezone.localdate(),
            branch=north,
        )

        self.client.force_login(user)
        response = self.client.get(reverse("core:dashboard"))

        self.assertEqual(response.context["active_students"], 1)
        self.assertEqual(response.context["active_staff"], 1)
        self.assertEqual(response.context["current_branch"], main)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
    def test_logged_out_production_404_has_visible_content(self):
        response = self.client.get("/this-page-does-not-exist/")

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Page not found", status_code=404)
        self.assertContains(response, "Go to sign in", status_code=404)


class AdminBranchScopeTests(TestCase):
    def test_operational_admin_lists_are_limited_to_linked_branch(self):
        main = Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        north = Branch.objects.create(branch_code="NORTH", branch_name="North Centre")
        category = StudentCategory.objects.create(name="Job Seeker")
        Student.objects.create(
            first_name="Visible Student",
            phone="9876543210",
            category=category,
            branch=main,
        )
        Student.objects.create(
            first_name="Hidden Student",
            phone="9876543211",
            category=category,
            branch=north,
        )
        user = User.objects.create_user(
            username="branch-admin",
            password="safe-pass-123",
            is_staff=True,
        )
        user.groups.add(Group.objects.create(name="Branch Administrator"))
        permissions = Permission.objects.filter(
            codename__in=("view_branch", "view_student", "view_staff")
        )
        user.user_permissions.add(*permissions)
        Staff.objects.create(
            staff_code="ADM-1",
            user=user,
            first_name="Visible Manager",
            phone="9876543212",
            designation="Manager",
            joining_date=timezone.localdate(),
            branch=main,
        )
        Staff.objects.create(
            staff_code="TRN-2",
            first_name="Hidden Trainer",
            phone="9876543213",
            designation="Trainer",
            joining_date=timezone.localdate(),
            branch=north,
        )
        self.client.force_login(user)

        branch_response = self.client.get(reverse("admin:core_branch_changelist"))
        student_response = self.client.get(reverse("admin:students_student_changelist"))
        staff_response = self.client.get(reverse("admin:staff_staff_changelist"))

        self.assertContains(branch_response, "Main Centre")
        self.assertNotContains(branch_response, "North Centre")
        self.assertContains(student_response, "Visible Student")
        self.assertNotContains(student_response, "Hidden Student")
        self.assertContains(staff_response, "Visible Manager")
        self.assertNotContains(staff_response, "Hidden Trainer")


class ProtectedMediaTests(TestCase):
    def setUp(self):
        self.media_directory = TemporaryDirectory()
        self.settings_override = override_settings(MEDIA_ROOT=self.media_directory.name)
        self.settings_override.enable()

    def tearDown(self):
        self.settings_override.disable()
        self.media_directory.cleanup()

    def test_student_photo_requires_login_permission_and_branch_access(self):
        main = Branch.objects.create(branch_code="MAIN", branch_name="Main Centre")
        north = Branch.objects.create(branch_code="NORTH", branch_name="North Centre")
        category = StudentCategory.objects.create(name="School Student")
        visible_path = "students/photos/visible.png"
        hidden_path = "students/photos/hidden.png"
        for relative_path in (visible_path, hidden_path):
            file_path = Path(self.media_directory.name) / relative_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_bytes(b"profile-image")
        Student.objects.create(
            first_name="Visible",
            phone="9876543210",
            category=category,
            branch=main,
            photo=visible_path,
        )
        Student.objects.create(
            first_name="Hidden",
            phone="9876543211",
            category=category,
            branch=north,
            photo=hidden_path,
        )
        user = User.objects.create_user(username="photo-viewer", password="safe-pass-123")
        user.groups.add(Group.objects.create(name="Receptionist"))
        user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="students",
                codename="view_student",
            )
        )
        Staff.objects.create(
            staff_code="REC-1",
            user=user,
            first_name="Reception",
            phone="9876543212",
            designation="Receptionist",
            joining_date=timezone.localdate(),
            branch=main,
        )

        anonymous_response = self.client.get(
            reverse("protected_media", kwargs={"path": visible_path})
        )
        self.assertEqual(anonymous_response.status_code, 302)

        self.client.force_login(user)
        visible_response = self.client.get(
            reverse("protected_media", kwargs={"path": visible_path})
        )
        hidden_response = self.client.get(
            reverse("protected_media", kwargs={"path": hidden_path})
        )

        self.assertEqual(visible_response.status_code, 200)
        self.assertEqual(b"".join(visible_response.streaming_content), b"profile-image")
        self.assertEqual(hidden_response.status_code, 404)
