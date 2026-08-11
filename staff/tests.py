from datetime import date
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from core.models import Branch

from .admin import StaffAdmin
from .forms import StaffForm
from .models import MAX_PHOTO_SIZE, Staff, validate_photo_size
from .services import set_staff_active


class StaffTestMixin:
    @classmethod
    def setUpTestData(cls):
        cls.branch = Branch.objects.create(
            branch_code="MAIN",
            branch_name="Main Branch",
        )

    def staff_data(self, **overrides):
        data = {
            "staff_code": "STF-001",
            "first_name": "Anita",
            "last_name": "Rao",
            "phone": "+91 9876543210",
            "email": "anita@example.com",
            "address": "12 Lake Road",
            "designation": "Trainer",
            "joining_date": date(2026, 8, 1),
            "qualification": "MCA",
            "specialization": "Python",
            "branch": self.branch,
        }
        data.update(overrides)
        return data

    def create_staff(self, **overrides):
        return Staff.objects.create(**self.staff_data(**overrides))


class StaffModelTests(StaffTestMixin, TestCase):
    def test_staff_code_and_core_text_are_normalized_on_save(self):
        staff_member = self.create_staff(
            staff_code="  stf-101  ",
            first_name="  Anita ",
            last_name=" Rao  ",
            email=" ANITA@EXAMPLE.COM ",
        )

        self.assertEqual(staff_member.staff_code, "STF-101")
        self.assertEqual(staff_member.full_name, "Anita Rao")
        self.assertEqual(staff_member.email, "anita@example.com")
        self.assertEqual(str(staff_member), "STF-101 - Anita Rao")

    def test_full_clean_normalizes_before_validating_unique_code(self):
        self.create_staff(staff_code="STF-101")
        duplicate = Staff(**self.staff_data(staff_code=" stf-101 "))

        with self.assertRaises(ValidationError) as error:
            duplicate.full_clean()

        self.assertIn("staff_code", error.exception.message_dict)
        self.assertEqual(duplicate.staff_code, "STF-101")

    def test_staff_code_is_manually_required(self):
        form = StaffForm(data=self.form_data(staff_code=""))

        self.assertFalse(form.is_valid())
        self.assertIn("staff_code", form.errors)

    def test_deleting_linked_user_keeps_staff_history(self):
        user = get_user_model().objects.create_user("trainer", password="secret")
        staff_member = self.create_staff(user=user)

        user.delete()
        staff_member.refresh_from_db()

        self.assertIsNone(staff_member.user)

    def test_photo_size_validator_rejects_files_over_five_mb(self):
        photo = SimpleUploadedFile("portrait.jpg", b"x" * (MAX_PHOTO_SIZE + 1))

        with self.assertRaisesMessage(ValidationError, "must not exceed 5 MB"):
            validate_photo_size(photo)

    def test_form_rejects_non_image_disguised_as_photo(self):
        photo = SimpleUploadedFile(
            "portrait.jpg",
            b"this is not an image",
            content_type="image/jpeg",
        )
        form = StaffForm(data=self.form_data(), files={"photo": photo})

        self.assertFalse(form.is_valid())
        self.assertIn("photo", form.errors)

    def form_data(self, **overrides):
        data = self.staff_data()
        data["branch"] = str(self.branch.pk)
        data["joining_date"] = "2026-08-01"
        data["user"] = ""
        data.update(overrides)
        return data


class StaffServiceTests(StaffTestMixin, TestCase):
    def test_deactivation_disables_linked_user(self):
        user = get_user_model().objects.create_user("trainer", password="secret")
        staff_member = self.create_staff(user=user)

        set_staff_active(staff_id=staff_member.pk, active=False)
        staff_member.refresh_from_db()
        user.refresh_from_db()

        self.assertEqual(staff_member.status, Staff.Status.INACTIVE)
        self.assertFalse(user.is_active)

    def test_deactivation_rolls_back_if_linked_user_cannot_be_disabled(self):
        user = get_user_model().objects.create_user("trainer", password="secret")
        staff_member = self.create_staff(user=user)

        with mock.patch.object(user.__class__, "save", side_effect=RuntimeError("failure")):
            with self.assertRaisesMessage(RuntimeError, "failure"):
                set_staff_active(staff_id=staff_member.pk, active=False)

        staff_member.refresh_from_db()
        self.assertEqual(staff_member.status, Staff.Status.ACTIVE)

    def test_reactivation_does_not_automatically_enable_login(self):
        user = get_user_model().objects.create_user(
            "trainer", password="secret", is_active=False
        )
        staff_member = self.create_staff(user=user, status=Staff.Status.INACTIVE)

        set_staff_active(staff_id=staff_member.pk, active=True)
        staff_member.refresh_from_db()
        user.refresh_from_db()

        self.assertEqual(staff_member.status, Staff.Status.ACTIVE)
        self.assertFalse(user.is_active)


class StaffViewTests(StaffTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.operator = get_user_model().objects.create_user(
            "manager", password="test-password"
        )
        permissions = Permission.objects.filter(
            content_type__app_label="staff",
            codename__in=("view_staff", "add_staff", "change_staff"),
        )
        cls.operator.user_permissions.add(*permissions)

    def setUp(self):
        self.client.force_login(self.operator)

    def test_anonymous_user_is_redirected_to_login(self):
        self.client.logout()

        response = self.client.get(reverse("staff:staff_list"))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_authenticated_user_without_permission_receives_403(self):
        unprivileged = get_user_model().objects.create_user(
            "unprivileged", password="test-password"
        )
        self.client.force_login(unprivileged)

        response = self.client.get(reverse("staff:staff_list"))

        self.assertEqual(response.status_code, 403)

    def test_list_searches_each_name_term_and_filters_status_and_branch(self):
        matching = self.create_staff(staff_code="STF-101")
        other_branch = Branch.objects.create(
            branch_code="NORTH", branch_name="North Branch"
        )
        self.create_staff(
            staff_code="STF-102",
            first_name="Ravi",
            last_name="Kumar",
            branch=other_branch,
            status=Staff.Status.INACTIVE,
        )

        response = self.client.get(
            reverse("staff:staff_list"),
            {"q": "Anita Rao", "status": "ACTIVE", "branch": self.branch.pk},
        )

        self.assertContains(response, matching.staff_code)
        self.assertNotContains(response, "STF-102")

    def test_create_view_normalizes_staff_code(self):
        response = self.client.post(
            reverse("staff:staff_create"),
            self.form_data(staff_code=" stf-201 "),
        )

        staff_member = Staff.objects.get(staff_code="STF-201")
        self.assertRedirects(response, staff_member.get_absolute_url())

    def test_detail_and_edit_pages_render(self):
        staff_member = self.create_staff()

        detail_response = self.client.get(staff_member.get_absolute_url())
        edit_response = self.client.get(
            reverse("staff:staff_update", kwargs={"pk": staff_member.pk})
        )

        self.assertContains(detail_response, "Anita Rao")
        self.assertContains(edit_response, "Edit staff member")

    def test_status_endpoint_is_post_only(self):
        staff_member = self.create_staff()

        response = self.client.get(
            reverse("staff:staff_toggle_status", kwargs={"pk": staff_member.pk})
        )

        self.assertEqual(response.status_code, 405)

    def test_deactivate_view_disables_linked_login(self):
        linked_user = get_user_model().objects.create_user(
            "linked-trainer", password="secret"
        )
        staff_member = self.create_staff(user=linked_user)

        response = self.client.post(
            reverse("staff:staff_toggle_status", kwargs={"pk": staff_member.pk}),
            {"status": Staff.Status.INACTIVE},
        )
        staff_member.refresh_from_db()
        linked_user.refresh_from_db()

        self.assertRedirects(response, staff_member.get_absolute_url())
        self.assertEqual(staff_member.status, Staff.Status.INACTIVE)
        self.assertFalse(linked_user.is_active)

    def test_reactivate_view_leaves_linked_login_disabled(self):
        linked_user = get_user_model().objects.create_user(
            "linked-trainer", password="secret", is_active=False
        )
        staff_member = self.create_staff(
            user=linked_user,
            status=Staff.Status.INACTIVE,
        )

        self.client.post(
            reverse("staff:staff_toggle_status", kwargs={"pk": staff_member.pk}),
            {"status": Staff.Status.ACTIVE},
        )
        staff_member.refresh_from_db()
        linked_user.refresh_from_db()

        self.assertEqual(staff_member.status, Staff.Status.ACTIVE)
        self.assertFalse(linked_user.is_active)

    def staff_data(self, **overrides):
        return StaffTestMixin.staff_data(self, **overrides)

    def form_data(self, **overrides):
        data = self.staff_data()
        data["branch"] = str(self.branch.pk)
        data["joining_date"] = "2026-08-01"
        data["user"] = ""
        data.update(overrides)
        return data


class StaffAdminTests(StaffTestMixin, TestCase):
    def test_admin_does_not_expose_hard_delete(self):
        model_admin = StaffAdmin(Staff, admin.site)

        self.assertFalse(model_admin.has_delete_permission(request=None))


class StaffBranchIsolationTests(StaffTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other_branch = Branch.objects.create(
            branch_code="NORTH",
            branch_name="North Branch",
        )
        cls.branch_admin_group = Group.objects.create(name="Branch Administrator")
        cls.receptionist_group = Group.objects.create(name="Receptionist")
        cls.super_admin_group = Group.objects.create(name="Super Administrator")
        cls.staff_permissions = list(
            Permission.objects.filter(
                content_type__app_label="staff",
                codename__in=("view_staff", "add_staff", "change_staff"),
            )
        )

        cls.branch_user = get_user_model().objects.create_user(
            "branch-manager",
            password="test-password",
        )
        cls.branch_user.groups.add(cls.branch_admin_group)
        cls.branch_user.user_permissions.add(*cls.staff_permissions)
        cls.branch_profile = Staff.objects.create(
            staff_code="MGR-001",
            first_name="Branch",
            last_name="Manager",
            phone="9876543210",
            designation="Manager",
            joining_date=date(2026, 8, 1),
            branch=cls.branch,
            user=cls.branch_user,
        )

        cls.unlinked_user = get_user_model().objects.create_user(
            "unlinked-receptionist",
            password="test-password",
        )
        cls.unlinked_user.groups.add(cls.receptionist_group)
        cls.unlinked_user.user_permissions.add(*cls.staff_permissions)

    def setUp(self):
        self.client.force_login(self.branch_user)

    def form_data(self, **overrides):
        data = {
            "staff_code": "STF-301",
            "first_name": "Same",
            "last_name": "Branch",
            "phone": "9876543210",
            "email": "same@example.com",
            "address": "Main Road",
            "designation": "Trainer",
            "joining_date": "2026-08-01",
            "qualification": "BCA",
            "specialization": "Python",
            "branch": str(self.branch.pk),
            "user": "",
        }
        data.update(overrides)
        return data

    def test_branch_role_list_only_contains_same_branch_staff(self):
        same_branch = self.create_staff(staff_code="STF-301")
        other_branch = self.create_staff(
            staff_code="STF-302",
            branch=self.other_branch,
        )

        response = self.client.get(reverse("staff:staff_list"))

        self.assertContains(response, same_branch.staff_code)
        self.assertNotContains(response, other_branch.staff_code)
        self.assertQuerySetEqual(
            response.context["branches"],
            [self.branch],
        )

    def test_cross_branch_detail_edit_and_toggle_urls_return_404(self):
        other_branch_staff = self.create_staff(
            staff_code="STF-302",
            branch=self.other_branch,
        )

        detail = self.client.get(
            reverse("staff:staff_detail", kwargs={"pk": other_branch_staff.pk})
        )
        edit = self.client.get(
            reverse("staff:staff_update", kwargs={"pk": other_branch_staff.pk})
        )
        toggle = self.client.post(
            reverse(
                "staff:staff_toggle_status",
                kwargs={"pk": other_branch_staff.pk},
            ),
            {"status": Staff.Status.INACTIVE},
        )

        self.assertEqual(detail.status_code, 404)
        self.assertEqual(edit.status_code, 404)
        self.assertEqual(toggle.status_code, 404)
        other_branch_staff.refresh_from_db()
        self.assertEqual(other_branch_staff.status, Staff.Status.ACTIVE)

    def test_branch_choices_are_limited_to_linked_profile_branch(self):
        create_response = self.client.get(reverse("staff:staff_create"))
        same_branch_staff = self.create_staff(staff_code="STF-303")
        update_response = self.client.get(
            reverse("staff:staff_update", kwargs={"pk": same_branch_staff.pk})
        )

        self.assertQuerySetEqual(
            create_response.context["form"].fields["branch"].queryset,
            [self.branch],
        )
        self.assertQuerySetEqual(
            update_response.context["form"].fields["branch"].queryset,
            [self.branch],
        )

    def test_cross_branch_create_form_tampering_is_rejected(self):
        response = self.client.post(
            reverse("staff:staff_create"),
            self.form_data(
                staff_code="STF-304",
                branch=str(self.other_branch.pk),
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertFormError(
            response.context["form"],
            "branch",
            "Select the branch assigned to your staff profile.",
        )
        self.assertFalse(Staff.objects.filter(staff_code="STF-304").exists())

    def test_cross_branch_update_form_tampering_is_rejected(self):
        same_branch_staff = self.create_staff(staff_code="STF-305")

        response = self.client.post(
            reverse("staff:staff_update", kwargs={"pk": same_branch_staff.pk}),
            self.form_data(
                staff_code=same_branch_staff.staff_code,
                branch=str(self.other_branch.pk),
            ),
        )

        self.assertEqual(response.status_code, 200)

        self.assertFormError(
            response.context["form"],
            "branch",
            "Select the branch assigned to your staff profile.",
        )
        same_branch_staff.refresh_from_db()
        self.assertEqual(same_branch_staff.branch, self.branch)

    def test_unlinked_operational_role_sees_no_staff_or_branch_choices(self):
        self.create_staff(staff_code="STF-306")
        self.client.force_login(self.unlinked_user)

        list_response = self.client.get(reverse("staff:staff_list"))
        create_response = self.client.get(reverse("staff:staff_create"))

        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(list(list_response.context["staff_members"]), [])
        self.assertEqual(
            list(create_response.context["form"].fields["branch"].queryset),
            [],
        )

    def test_super_administrator_group_remains_global(self):
        global_user = get_user_model().objects.create_user(
            "system-admin",
            password="test-password",
        )
        global_user.groups.add(self.super_admin_group, self.branch_admin_group)
        global_user.user_permissions.add(*self.staff_permissions)
        other_branch_staff = self.create_staff(
            staff_code="STF-307",
            branch=self.other_branch,
        )
        self.client.force_login(global_user)

        response = self.client.get(
            reverse("staff:staff_detail", kwargs={"pk": other_branch_staff.pk})
        )

        self.assertEqual(response.status_code, 200)

    def test_direct_permission_user_without_operational_group_remains_global(self):
        direct_user = get_user_model().objects.create_user(
            "direct-permission-user",
            password="test-password",
        )
        direct_user.user_permissions.add(*self.staff_permissions)
        other_branch_staff = self.create_staff(
            staff_code="STF-308",
            branch=self.other_branch,
        )
        self.client.force_login(direct_user)

        response = self.client.get(
            reverse("staff:staff_detail", kwargs={"pk": other_branch_staff.pk})
        )

        self.assertEqual(response.status_code, 200)


class StaffAccountLinkSecurityTests(StaffTestMixin, TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(
            "branch-manager",
            password="test-password",
        )
        self.actor.groups.add(Group.objects.create(name="Branch Administrator"))
        permissions = Permission.objects.filter(
            content_type__app_label="staff",
            codename__in=("add_staff", "change_staff", "view_staff"),
        )
        self.actor.user_permissions.add(*permissions)
        Staff.objects.create(
            **self.staff_data(
                staff_code="MGR-001",
                first_name="Branch",
                last_name="Manager",
                user=self.actor,
            )
        )
        self.client.force_login(self.actor)

    def test_staff_manager_cannot_assign_a_login_account(self):
        privileged = get_user_model().objects.create_superuser(
            "root-account",
            email="root@example.com",
            password="test-password",
        )
        data = self.staff_data(
            staff_code="STF-SEC-1",
            first_name="New",
            last_name="Trainer",
        )
        data = {
            key: value.pk if hasattr(value, "pk") else value
            for key, value in data.items()
        }
        data["user"] = privileged.pk

        response = self.client.post(reverse("staff:staff_create"), data)

        created = Staff.objects.get(staff_code="STF-SEC-1")
        self.assertRedirects(response, created.get_absolute_url())
        self.assertIsNone(created.user_id)

    def test_staff_manager_cannot_deactivate_privileged_linked_account(self):
        privileged = get_user_model().objects.create_superuser(
            "protected-root",
            email="root@example.com",
            password="test-password",
        )
        target = Staff.objects.create(
            **self.staff_data(
                staff_code="STF-SEC-2",
                first_name="Protected",
                last_name="Administrator",
                user=privileged,
            )
        )

        response = self.client.post(
            reverse("staff:staff_toggle_status", kwargs={"pk": target.pk}),
            {"status": Staff.Status.INACTIVE},
        )

        self.assertEqual(response.status_code, 403)
        target.refresh_from_db()
        privileged.refresh_from_db()
        self.assertEqual(target.status, Staff.Status.ACTIVE)
        self.assertTrue(privileged.is_active)

    def test_account_administrator_can_link_an_unassigned_user(self):
        account_admin = get_user_model().objects.create_superuser(
            "account-admin",
            email="admin@example.com",
            password="test-password",
        )
        login_account = get_user_model().objects.create_user(
            "new-trainer-login",
            password="test-password",
        )
        self.client.force_login(account_admin)
        data = self.staff_data(
            staff_code="STF-SEC-3",
            first_name="Linked",
            last_name="Trainer",
        )
        data = {
            key: value.pk if hasattr(value, "pk") else value
            for key, value in data.items()
        }
        data["user"] = login_account.pk

        response = self.client.post(reverse("staff:staff_create"), data)

        created = Staff.objects.get(staff_code="STF-SEC-3")
        self.assertRedirects(response, created.get_absolute_url())
        self.assertEqual(created.user, login_account)
