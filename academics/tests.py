from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from .forms import CourseModuleForm, CourseTopicForm
from .models import Course, CourseModule, CourseTopic


def make_course(code="DCA", name="Diploma in Computer Applications", **kwargs):
    values = {
        "course_code": code,
        "name": name,
        "default_fee": Decimal("12000.00"),
    }
    values.update(kwargs)
    return Course.objects.create(**values)


class CourseModelTests(TestCase):
    def test_course_code_is_trimmed_uppercased_and_stays_stable(self):
        course = make_course("  cpp-101  ", "C++ Programming")

        self.assertEqual(course.course_code, "CPP-101")
        course.name = "Modern C++ Programming"
        course.save()
        course.refresh_from_db()
        self.assertEqual(course.course_code, "CPP-101")

    def test_normalized_course_code_is_unique(self):
        make_course("DCA")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_course("  dca  ", "Duplicate")

    def test_course_code_rejects_spaces_and_unsupported_characters(self):
        course = Course(
            course_code="bad code!",
            name="Invalid",
            default_fee=Decimal("1.00"),
        )

        with self.assertRaises(ValidationError):
            course.full_clean()

    def test_money_and_hour_values_use_decimal_fields(self):
        self.assertEqual(Course._meta.get_field("default_fee").get_internal_type(), "DecimalField")
        self.assertEqual(
            Course._meta.get_field("planned_training_hours").get_internal_type(),
            "DecimalField",
        )
        self.assertEqual(
            CourseTopic._meta.get_field("estimated_hours").get_internal_type(),
            "DecimalField",
        )

    def test_negative_course_fee_is_rejected_by_validation_and_database(self):
        course = Course(
            course_code="NEG-FEE",
            name="Invalid fee",
            default_fee=Decimal("-0.01"),
        )
        with self.assertRaises(ValidationError):
            course.full_clean()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Course.objects.create(
                    course_code="NEG-DB",
                    name="Invalid fee at database",
                    default_fee=Decimal("-0.01"),
                )

    def test_negative_planned_hours_are_rejected_by_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_course("NEG-HOURS", planned_training_hours=Decimal("-0.25"))


class CourseHierarchyConstraintTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = make_course()
        cls.other_course = make_course("TALLY", "Tally Prime")

    def test_modules_and_topics_follow_sequence_order(self):
        second = CourseModule.objects.create(
            course=self.course,
            title="Second module",
            sequence=2,
        )
        first = CourseModule.objects.create(
            course=self.course,
            title="First module",
            sequence=1,
        )
        CourseTopic.objects.create(module=first, title="Second topic", sequence=2)
        CourseTopic.objects.create(module=first, title="First topic", sequence=1)

        self.assertEqual(list(self.course.modules.all()), [first, second])
        self.assertEqual(
            list(first.topics.values_list("title", flat=True)),
            ["First topic", "Second topic"],
        )

    def test_module_sequence_is_unique_within_course_only(self):
        CourseModule.objects.create(course=self.course, title="Basics", sequence=1)
        CourseModule.objects.create(
            course=self.other_course,
            title="Basics",
            sequence=1,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CourseModule.objects.create(
                    course=self.course,
                    title="Duplicate order",
                    sequence=1,
                )

    def test_topic_sequence_is_unique_within_module_only(self):
        module = CourseModule.objects.create(
            course=self.course,
            title="Computer fundamentals",
            sequence=1,
        )
        other_module = CourseModule.objects.create(
            course=self.course,
            title="Office tools",
            sequence=2,
        )
        CourseTopic.objects.create(module=module, title="Hardware", sequence=1)
        CourseTopic.objects.create(module=other_module, title="Writer", sequence=1)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CourseTopic.objects.create(
                    module=module,
                    title="Duplicate order",
                    sequence=1,
                )

    def test_sequences_must_be_greater_than_zero(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CourseModule.objects.create(
                    course=self.course,
                    title="Invalid module",
                    sequence=0,
                )

        module = CourseModule.objects.create(
            course=self.course,
            title="Valid module",
            sequence=1,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CourseTopic.objects.create(
                    module=module,
                    title="Invalid topic",
                    sequence=0,
                )

    def test_negative_estimated_topic_hours_are_rejected(self):
        module = CourseModule.objects.create(
            course=self.course,
            title="Computer fundamentals",
            sequence=1,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CourseTopic.objects.create(
                    module=module,
                    title="Invalid duration",
                    sequence=1,
                    estimated_hours=Decimal("-0.25"),
                )

    def test_nested_forms_report_duplicate_sequences_without_database_error(self):
        module = CourseModule.objects.create(
            course=self.course,
            title="Computer fundamentals",
            sequence=1,
        )
        CourseTopic.objects.create(module=module, title="Hardware", sequence=1)

        module_form = CourseModuleForm(
            data={
                "title": "Duplicate module order",
                "description": "",
                "sequence": 1,
                "is_active": True,
            },
            course=self.course,
        )
        topic_form = CourseTopicForm(
            data={
                "title": "Duplicate topic order",
                "description": "",
                "sequence": 1,
                "estimated_hours": "1.00",
                "is_active": True,
            },
            module=module,
        )

        self.assertFalse(module_form.is_valid())
        self.assertIn("sequence", module_form.errors)
        self.assertFalse(topic_form.is_valid())
        self.assertIn("sequence", topic_form.errors)


class AcademicViewPermissionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.no_permission_user = user_model.objects.create_user(
            username="no-academic-access",
            password="test-pass-123",
        )
        cls.viewer = user_model.objects.create_user(
            username="course-viewer",
            password="test-pass-123",
        )
        cls.editor = user_model.objects.create_user(
            username="course-editor",
            password="test-pass-123",
        )
        cls.course = make_course()
        cls.inactive_course = make_course("OLD", "Old Course", is_active=False)
        cls.module = CourseModule.objects.create(
            course=cls.course,
            title="Computer fundamentals",
            sequence=1,
        )
        cls.topic = CourseTopic.objects.create(
            module=cls.module,
            title="Computer hardware",
            sequence=1,
        )

        cls._grant(cls.viewer, "view_course")
        cls._grant(
            cls.editor,
            "view_course",
            "add_course",
            "change_course",
            "add_coursemodule",
            "change_coursemodule",
            "add_coursetopic",
            "change_coursetopic",
        )

    @staticmethod
    def _grant(user, *codenames):
        permissions = Permission.objects.filter(
            content_type__app_label="academics",
            codename__in=codenames,
        )
        user.user_permissions.add(*permissions)

    def test_anonymous_user_is_redirected_to_login(self):
        urls = (
            reverse("academics:course_list"),
            reverse("academics:course_detail", args=(self.course.pk,)),
            reverse("academics:course_create"),
        )

        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("next=", response.url)

    def test_authenticated_user_without_permission_gets_forbidden(self):
        self.client.force_login(self.no_permission_user)

        self.assertEqual(
            self.client.get(reverse("academics:course_list")).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("academics:course_toggle_status", args=(self.course.pk,))
            ).status_code,
            403,
        )

    def test_view_permission_allows_list_detail_search_and_status_filter(self):
        self.client.force_login(self.viewer)

        list_response = self.client.get(reverse("academics:course_list"))
        detail_response = self.client.get(
            reverse("academics:course_detail", args=(self.course.pk,))
        )
        search_response = self.client.get(
            reverse("academics:course_list"),
            {"q": "DCA", "status": "active"},
        )
        inactive_response = self.client.get(
            reverse("academics:course_list"),
            {"status": "inactive"},
        )

        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(search_response, self.course.name)
        self.assertNotContains(search_response, self.inactive_course.name)
        self.assertContains(inactive_response, self.inactive_course.name)
        self.assertNotContains(inactive_response, self.course.name)
        self.assertNotContains(detail_response, "Edit course")

    def test_viewer_cannot_create_change_or_toggle(self):
        self.client.force_login(self.viewer)

        self.assertEqual(
            self.client.get(reverse("academics:course_create")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("academics:course_update", args=(self.course.pk,))
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                reverse("academics:course_toggle_status", args=(self.course.pk,))
            ).status_code,
            403,
        )

        nested_requests = (
            (
                "get",
                reverse("academics:module_create", args=(self.course.pk,)),
            ),
            (
                "get",
                reverse(
                    "academics:module_update",
                    args=(self.course.pk, self.module.pk),
                ),
            ),
            (
                "post",
                reverse(
                    "academics:module_toggle_status",
                    args=(self.course.pk, self.module.pk),
                ),
            ),
            (
                "get",
                reverse(
                    "academics:topic_create",
                    args=(self.course.pk, self.module.pk),
                ),
            ),
            (
                "get",
                reverse(
                    "academics:topic_update",
                    args=(self.course.pk, self.module.pk, self.topic.pk),
                ),
            ),
            (
                "post",
                reverse(
                    "academics:topic_toggle_status",
                    args=(self.course.pk, self.module.pk, self.topic.pk),
                ),
            ),
        )
        for method, url in nested_requests:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 403)

    def test_editor_can_render_every_academic_form(self):
        self.client.force_login(self.editor)
        urls = (
            reverse("academics:course_create"),
            reverse("academics:course_update", args=(self.course.pk,)),
            reverse("academics:module_create", args=(self.course.pk,)),
            reverse(
                "academics:module_update",
                args=(self.course.pk, self.module.pk),
            ),
            reverse(
                "academics:topic_create",
                args=(self.course.pk, self.module.pk),
            ),
            reverse(
                "academics:topic_update",
                args=(self.course.pk, self.module.pk, self.topic.pk),
            ),
        )

        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_editor_can_create_and_normalize_course(self):
        self.client.force_login(self.editor)

        response = self.client.post(
            reverse("academics:course_create"),
            {
                "course_code": "  cpp-advanced  ",
                "name": "Advanced C++",
                "description": "Advanced language topics",
                "approximate_duration_text": "2 months",
                "planned_training_hours": "80.00",
                "default_fee": "15000.00",
                "is_active": True,
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Course.objects.filter(course_code="CPP-ADVANCED").exists())

    def test_editor_can_add_nested_module_and_topic(self):
        self.client.force_login(self.editor)

        module_response = self.client.post(
            reverse("academics:module_create", args=(self.course.pk,)),
            {
                "title": "Office applications",
                "description": "",
                "sequence": 2,
                "is_active": True,
            },
        )
        module = CourseModule.objects.get(
            course=self.course,
            title="Office applications",
        )
        topic_response = self.client.post(
            reverse("academics:topic_create", args=(self.course.pk, module.pk)),
            {
                "title": "Word processing",
                "description": "",
                "sequence": 1,
                "estimated_hours": "8.00",
                "is_active": True,
            },
        )

        self.assertEqual(module_response.status_code, 302)
        self.assertEqual(topic_response.status_code, 302)
        self.assertTrue(
            CourseTopic.objects.filter(
                module=module,
                title="Word processing",
            ).exists()
        )

    def test_nested_route_rejects_a_parent_mismatch(self):
        other_course = make_course("OTHER", "Other course")
        self.client.force_login(self.editor)

        response = self.client.get(
            reverse(
                "academics:topic_update",
                args=(other_course.pk, self.module.pk, self.topic.pk),
            )
        )

        self.assertEqual(response.status_code, 404)

    def test_status_endpoints_are_post_only_and_change_state(self):
        self.client.force_login(self.editor)
        course_url = reverse(
            "academics:course_toggle_status",
            args=(self.course.pk,),
        )
        module_url = reverse(
            "academics:module_toggle_status",
            args=(self.course.pk, self.module.pk),
        )
        topic_url = reverse(
            "academics:topic_toggle_status",
            args=(self.course.pk, self.module.pk, self.topic.pk),
        )

        self.assertEqual(self.client.get(course_url).status_code, 405)
        self.assertEqual(self.client.get(module_url).status_code, 405)
        self.assertEqual(self.client.get(topic_url).status_code, 405)

        self.assertEqual(
            self.client.post(course_url, {"is_active": "0"}).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(module_url, {"is_active": "0"}).status_code,
            302,
        )
        self.assertEqual(
            self.client.post(topic_url, {"is_active": "0"}).status_code,
            302,
        )
        self.course.refresh_from_db()
        self.module.refresh_from_db()
        self.topic.refresh_from_db()
        self.assertFalse(self.course.is_active)
        self.assertFalse(self.module.is_active)
        self.assertFalse(self.topic.is_active)

    def test_no_hard_delete_routes_are_exposed(self):
        for name in ("course_delete", "module_delete", "topic_delete"):
            with self.subTest(name=name), self.assertRaises(NoReverseMatch):
                reverse(f"academics:{name}", args=(self.course.pk,))
