import re
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import Course
from core.models import Branch
from enrollments.models import Enrollment
from staff.models import Staff

from .access import BRANCH_SCOPED_GROUPS
from .forms import StudentForm
from .models import MAX_PHOTO_SIZE, Student, StudentCategory


class StudentFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.branch = Branch.objects.create(branch_code="MAIN", branch_name="Main Branch")
        cls.category = StudentCategory.objects.create(name="College Student")

    def make_student(self, **overrides):
        values = {
            "first_name": "Anita",
            "last_name": "Rao",
            "phone": "+91 98765 43210",
            "category": self.category,
            "branch": self.branch,
        }
        values.update(overrides)
        return Student.objects.create(**values)


class StudentModelTests(StudentFixtureMixin, TestCase):
    def test_completed_master_record_rejects_ongoing_course(self):
        student = self.make_student()
        course = Course.objects.create(course_code="SAFE", name="Safety test")
        Enrollment.objects.create(
            student=student,
            course=course,
            branch=self.branch,
            status=Enrollment.Status.ACTIVE,
        )

        student.status = Student.Status.COMPLETED

        with self.assertRaises(ValidationError) as error:
            student.full_clean()
        self.assertIn("status", error.exception.message_dict)

    def test_student_code_is_generated_unique_and_stable(self):
        students = [self.make_student(first_name=f"Student {number}") for number in range(12)]
        codes = {student.student_code for student in students}

        self.assertEqual(len(codes), len(students))
        current_year = timezone.localdate().year
        for code in codes:
            self.assertRegex(code, rf"^IMM-{current_year}-[2-9A-HJ-NP-Z]{{4}}$")

        student = students[0]
        original_code = student.student_code
        student.first_name = "Updated"
        student.save()
        self.assertEqual(student.student_code, original_code)

    def test_code_generator_retries_a_collision(self):
        collision = f"IMM-{timezone.localdate().year}-AAAA"
        replacement = f"IMM-{timezone.localdate().year}-BBBB"
        self.make_student(student_code=collision)

        with patch(
            "students.models.generate_student_code",
            side_effect=(collision, replacement),
        ):
            student = self.make_student(first_name="Second")

        self.assertEqual(student.student_code, replacement)

    def test_generated_code_cannot_be_changed(self):
        student = self.make_student()
        student.student_code = "IMM-2000-ZZZZ"

        with self.assertRaises(ValidationError):
            student.save()

    def test_date_and_phone_validation(self):
        future_student = Student(
            first_name="Future",
            phone="not-a-phone",
            date_of_birth=timezone.localdate() + timedelta(days=1),
            category=self.category,
            branch=self.branch,
        )

        with self.assertRaises(ValidationError) as raised:
            future_student.full_clean()

        self.assertIn("date_of_birth", raised.exception.message_dict)
        self.assertIn("phone", raised.exception.message_dict)

    def test_joining_date_cannot_precede_date_of_birth(self):
        student = Student(
            first_name="Anita",
            phone="9876543210",
            date_of_birth=timezone.localdate(),
            joining_date=timezone.localdate() - timedelta(days=1),
            category=self.category,
            branch=self.branch,
        )

        with self.assertRaises(ValidationError) as raised:
            student.full_clean()

        self.assertIn("joining_date", raised.exception.message_dict)

    def test_category_name_is_normalized_and_case_insensitive_in_form(self):
        category = StudentCategory.objects.create(name="  Working   Professional  ")
        self.assertEqual(category.name, "Working Professional")

        from .forms import StudentCategoryForm

        form = StudentCategoryForm(
            data={"name": "working professional", "description": "", "is_active": True}
        )
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)

    def test_database_rejects_invalid_status(self):
        student = self.make_student()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Student.objects.filter(pk=student.pk).update(status="UNKNOWN")

    def test_category_with_students_is_protected_from_deletion(self):
        self.make_student()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.category.delete()

    def test_photo_size_and_type_are_validated(self):
        oversized = SimpleUploadedFile(
            "portrait.jpg",
            b"x" * (MAX_PHOTO_SIZE + 1),
            content_type="image/jpeg",
        )
        wrong_type = SimpleUploadedFile(
            "portrait.jpg",
            b"not-an-image",
            content_type="text/plain",
        )

        first = Student(
            first_name="Large",
            phone="9876543210",
            photo=oversized,
            category=self.category,
            branch=self.branch,
        )
        second = Student(
            first_name="Wrong",
            phone="9876543210",
            photo=wrong_type,
            category=self.category,
            branch=self.branch,
        )

        with self.assertRaises(ValidationError) as too_large:
            first.full_clean()
        with self.assertRaises(ValidationError) as wrong_mime:
            second.full_clean()
        self.assertIn("photo", too_large.exception.message_dict)
        self.assertIn("photo", wrong_mime.exception.message_dict)

    def test_image_form_rejects_spoofed_image_content(self):
        upload = SimpleUploadedFile(
            "portrait.jpg",
            b"this is not actually a JPEG",
            content_type="image/jpeg",
        )
        form = StudentForm(
            data={
                "first_name": "Anita",
                "phone": "9876543210",
                "category": self.category.pk,
                "branch": self.branch.pk,
                "joining_date": timezone.localdate().isoformat(),
                "status": Student.Status.ACTIVE,
            },
            files={"photo": upload},
        )

        self.assertFalse(form.is_valid())
        self.assertIn("photo", form.errors)


class StudentViewTests(StudentFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other_branch = Branch.objects.create(
            branch_code="NORTH", branch_name="North Branch"
        )
        cls.other_category = StudentCategory.objects.create(name="Job Seeker")
        cls.anita = Student.objects.create(
            first_name="Anita",
            last_name="Rao",
            reference_number="LEG-104",
            phone="9876543210",
            email="anita@example.com",
            category=cls.category,
            branch=cls.branch,
        )
        cls.rohan = Student.objects.create(
            first_name="Rohan",
            last_name="Sen",
            phone="9123456780",
            category=cls.other_category,
            branch=cls.other_branch,
            status=Student.Status.INACTIVE,
        )
        cls.user = get_user_model().objects.create_user(
            username="student-viewer", password="test-pass-123"
        )

    def grant(self, *codenames):
        permissions = Permission.objects.filter(
            content_type__app_label="students", codename__in=codenames
        )
        self.user.user_permissions.add(*permissions)
        # Clear Django's per-user permission cache when permissions are changed
        # during a test that has already authenticated the same user instance.
        for attribute in ("_perm_cache", "_user_perm_cache", "_group_perm_cache"):
            self.user.__dict__.pop(attribute, None)

    def test_anonymous_user_is_redirected_to_login(self):
        response = self.client.get(reverse("students:student_list"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)
        self.assertIn("next=", response.url)

    def test_authenticated_user_without_permission_gets_403(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("students:student_list"))

        self.assertEqual(response.status_code, 403)

    def test_user_with_view_permission_can_search_all_supported_identifiers(self):
        self.grant("view_student")
        self.client.force_login(self.user)

        searches = (
            "Anita Rao",
            self.anita.student_code,
            "LEG-104",
            "987654",
            "anita@example.com",
        )
        for query in searches:
            with self.subTest(query=query):
                response = self.client.get(
                    reverse("students:student_list"), {"q": query}
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Anita Rao")
                self.assertNotContains(response, "Rohan Sen")

    def test_student_list_filters_by_category_branch_and_status(self):
        self.grant("view_student")
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("students:student_list"),
            {
                "category": self.other_category.pk,
                "branch": self.other_branch.pk,
                "status": Student.Status.INACTIVE,
            },
        )

        self.assertContains(response, "Rohan Sen")
        self.assertNotContains(response, "Anita Rao")

    def test_student_master_records_have_separate_active_and_completed_tabs(self):
        completed = Student.objects.create(
            first_name="Completed",
            last_name="Learner",
            phone="9000000200",
            category=self.category,
            branch=self.branch,
            status=Student.Status.COMPLETED,
        )
        self.grant("view_student")
        self.client.force_login(self.user)

        active_page = self.client.get(reverse("students:student_list"))
        completed_page = self.client.get(
            reverse("students:student_list"),
            {"cohort": "completed"},
        )

        self.assertContains(active_page, "Anita Rao")
        self.assertNotContains(active_page, completed.full_name)
        self.assertContains(completed_page, completed.full_name)
        self.assertNotContains(completed_page, "Anita Rao")

    def test_student_profile_separates_ongoing_completed_and_closed_courses(self):
        active_course = Course.objects.create(course_code="ACT", name="Active course")
        completed_course = Course.objects.create(
            course_code="DONE", name="Completed course"
        )
        closed_course = Course.objects.create(course_code="STOP", name="Closed course")
        Enrollment.objects.create(
            student=self.anita,
            course=active_course,
            branch=self.branch,
            status=Enrollment.Status.ACTIVE,
        )
        Enrollment.objects.create(
            student=self.anita,
            course=completed_course,
            branch=self.branch,
            status=Enrollment.Status.COMPLETED,
            completion_date=timezone.localdate(),
        )
        Enrollment.objects.create(
            student=self.anita,
            course=closed_course,
            branch=self.branch,
            status=Enrollment.Status.CANCELLED,
        )
        self.grant("view_student")
        self.user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="enrollments",
                codename="view_enrollment",
            )
        )
        for attribute in ("_perm_cache", "_user_perm_cache", "_group_perm_cache"):
            self.user.__dict__.pop(attribute, None)
        self.client.force_login(self.user)

        response = self.client.get(self.anita.get_absolute_url())

        self.assertContains(response, "Ongoing courses")
        self.assertContains(response, "Completed courses")
        self.assertContains(response, "Closed courses")
        self.assertContains(response, "Active course")
        self.assertContains(response, "Completed course")
        self.assertContains(response, "Closed course")

    def test_create_requires_add_permission_and_generates_code(self):
        self.grant("view_student")
        self.client.force_login(self.user)
        url = reverse("students:student_create")
        data = {
            "first_name": "Meera",
            "last_name": "Das",
            "phone": "9988776655",
            "category": self.category.pk,
            "branch": self.branch.pk,
            "joining_date": timezone.localdate().isoformat(),
            "status": Student.Status.ACTIVE,
        }

        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.grant("add_student")
        response = self.client.post(url, data)

        student = Student.objects.get(first_name="Meera")
        self.assertRedirects(response, student.get_absolute_url())
        self.assertTrue(re.match(r"^IMM-\d{4}-[2-9A-HJ-NP-Z]{4}$", student.student_code))

    def test_status_change_is_post_only_and_requires_change_permission(self):
        url = reverse("students:student_toggle_status", args=(self.anita.pk,))
        self.grant("view_student")
        self.client.force_login(self.user)

        self.assertEqual(
            self.client.post(url, {"action": "deactivate"}).status_code,
            403,
        )
        self.grant("change_student")
        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url, {"action": "deactivate"})

        self.assertRedirects(response, self.anita.get_absolute_url())
        self.anita.refresh_from_db()
        self.assertEqual(self.anita.status, Student.Status.INACTIVE)

    def test_category_status_change_is_post_only(self):
        self.grant("view_studentcategory", "change_studentcategory")
        self.client.force_login(self.user)
        url = reverse(
            "students:category_toggle_status", args=(self.other_category.pk,)
        )

        self.assertEqual(self.client.get(url).status_code, 405)
        response = self.client.post(url, {"action": "deactivate"})

        self.assertRedirects(response, reverse("students:category_list"))
        self.other_category.refresh_from_db()
        self.assertFalse(self.other_category.is_active)


class StudentBranchIsolationTests(StudentFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other_branch = Branch.objects.create(
            branch_code="SOUTH", branch_name="South Branch"
        )
        cls.anita = Student.objects.create(
            first_name="Anita",
            last_name="Rao",
            phone="9876543210",
            category=cls.category,
            branch=cls.branch,
        )
        cls.rohan = Student.objects.create(
            first_name="Rohan",
            last_name="Sen",
            phone="9123456780",
            category=cls.category,
            branch=cls.other_branch,
        )
        for group_name in (*BRANCH_SCOPED_GROUPS, "Super Administrator"):
            Group.objects.get_or_create(name=group_name)

    def make_user(self, username, *, group_name=None, branch=None, permissions=()):
        user = get_user_model().objects.create_user(
            username=username,
            password="test-pass-123",
        )
        if group_name:
            user.groups.add(Group.objects.get(name=group_name))
        if permissions:
            user.user_permissions.add(
                *Permission.objects.filter(
                    content_type__app_label="students",
                    codename__in=permissions,
                )
            )
        if branch:
            Staff.objects.create(
                staff_code=f"STF-{username}".upper(),
                user=user,
                first_name=username.title(),
                phone="9000000000",
                designation="Staff",
                joining_date=timezone.localdate(),
                branch=branch,
            )
        return user

    def test_each_operational_role_sees_only_linked_staff_branch(self):
        for index, group_name in enumerate(sorted(BRANCH_SCOPED_GROUPS), start=1):
            with self.subTest(group=group_name):
                user = self.make_user(
                    f"branch-user-{index}",
                    group_name=group_name,
                    branch=self.branch,
                    permissions=("view_student", "add_student", "change_student"),
                )
                self.client.force_login(user)

                response = self.client.get(reverse("students:student_list"))
                create_response = self.client.get(
                    reverse("students:student_create")
                )

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, "Anita Rao")
                self.assertNotContains(response, "Rohan Sen")
                self.assertQuerySetEqual(
                    response.context["branches"],
                    [self.branch],
                )
                self.assertQuerySetEqual(
                    create_response.context["form"].fields["branch"].queryset,
                    [self.branch],
                )
                self.client.logout()

    def test_cross_branch_direct_urls_return_404(self):
        user = self.make_user(
            "branch-editor",
            group_name="Branch Administrator",
            branch=self.branch,
            permissions=("view_student", "change_student"),
        )
        self.client.force_login(user)

        detail_response = self.client.get(
            reverse("students:student_detail", args=(self.rohan.pk,))
        )
        update_response = self.client.get(
            reverse("students:student_update", args=(self.rohan.pk,))
        )
        toggle_response = self.client.post(
            reverse("students:student_toggle_status", args=(self.rohan.pk,)),
            {"action": "deactivate"},
        )

        self.assertEqual(detail_response.status_code, 404)
        self.assertEqual(update_response.status_code, 404)
        self.assertEqual(toggle_response.status_code, 404)
        self.rohan.refresh_from_db()
        self.assertEqual(self.rohan.status, Student.Status.ACTIVE)

    def test_submitted_branch_tampering_is_rejected_on_create_and_update(self):
        user = self.make_user(
            "branch-reception",
            group_name="Receptionist",
            branch=self.branch,
            permissions=("add_student", "change_student", "view_student"),
        )
        self.client.force_login(user)
        tampered_data = {
            "first_name": "Tampered",
            "last_name": "Branch",
            "phone": "9988776655",
            "category": self.category.pk,
            "branch": self.other_branch.pk,
            "joining_date": timezone.localdate().isoformat(),
            "status": Student.Status.ACTIVE,
        }

        create_response = self.client.post(
            reverse("students:student_create"),
            tampered_data,
        )
        update_response = self.client.post(
            reverse("students:student_update", args=(self.anita.pk,)),
            tampered_data,
        )

        self.assertEqual(create_response.status_code, 200)
        self.assertIn("branch", create_response.context["form"].errors)
        self.assertFalse(Student.objects.filter(first_name="Tampered").exists())
        self.assertEqual(update_response.status_code, 200)
        self.assertIn("branch", update_response.context["form"].errors)
        self.anita.refresh_from_db()
        self.assertEqual(self.anita.branch, self.branch)
        self.assertEqual(self.anita.first_name, "Anita")

    def test_unlinked_operational_user_has_empty_student_scope(self):
        user = self.make_user(
            "unlinked-accountant",
            group_name="Accountant",
            permissions=("view_student", "add_student"),
        )
        self.client.force_login(user)

        list_response = self.client.get(reverse("students:student_list"))
        detail_response = self.client.get(
            reverse("students:student_detail", args=(self.anita.pk,))
        )
        create_response = self.client.get(reverse("students:student_create"))

        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(list(list_response.context["students"]), [])
        self.assertEqual(detail_response.status_code, 404)
        self.assertEqual(
            list(create_response.context["form"].fields["branch"].queryset),
            [],
        )

    def test_super_administrator_and_direct_permission_users_remain_global(self):
        super_admin = self.make_user(
            "super-admin-group",
            group_name="Super Administrator",
            permissions=("view_student",),
        )
        direct_user = self.make_user(
            "bespoke-viewer",
            permissions=("view_student",),
        )

        for user in (super_admin, direct_user):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(reverse("students:student_list"))
                self.assertContains(response, "Anita Rao")
                self.assertContains(response, "Rohan Sen")
                self.client.logout()

    def test_category_student_counts_follow_branch_scope(self):
        branch_user = self.make_user(
            "category-manager",
            group_name="Branch Administrator",
            branch=self.branch,
            permissions=("view_studentcategory",),
        )
        self.client.force_login(branch_user)

        response = self.client.get(reverse("students:category_list"))

        category = next(item for item in response.context["categories"] if item.pk == self.category.pk)
        self.assertEqual(category.student_count, 1)

        unlinked_user = self.make_user(
            "category-unlinked",
            group_name="Receptionist",
            permissions=("view_studentcategory",),
        )
        self.client.force_login(unlinked_user)
        response = self.client.get(reverse("students:category_list"))
        category = next(item for item in response.context["categories"] if item.pk == self.category.pk)
        self.assertEqual(category.student_count, 0)
