from datetime import date, timedelta
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from academics.models import Course
from core.models import Branch
from students.models import Student, StudentCategory

from .admin import AuditLogAdmin
from .models import AuditLog, AuditLogImmutableError
from .services import log_event, model_snapshot


class AuditLogModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="auditor",
            password="test-password-123",
        )

    def make_event(self, **overrides):
        values = {
            "user": self.user,
            "action": "UPDATE",
            "object_type": "students.Student",
            "object_id": "STU-1",
            "description": "Student details changed.",
            "before_data": {"phone": "9000000000"},
            "after_data": {"phone": "9111111111"},
        }
        values.update(overrides)
        return AuditLog.objects.create(**values)

    def test_defaults_are_independent_and_newest_events_are_first(self):
        first = self.make_event(before_data={}, after_data={})
        second = self.make_event(
            object_id="STU-2",
            before_data={},
            after_data={},
        )

        first.before_data["changed"] = True
        self.assertEqual(second.before_data, {})
        self.assertEqual(
            list(AuditLog.objects.filter(action="UPDATE")),
            [second, first],
        )

    def test_instance_update_and_delete_are_blocked(self):
        event = self.make_event()
        event.description = "Attempted rewrite"

        with self.assertRaises(AuditLogImmutableError):
            event.save()
        with self.assertRaises(AuditLogImmutableError):
            event.delete()

        event.refresh_from_db()
        self.assertEqual(event.description, "Student details changed.")

    def test_public_bulk_mutation_apis_are_blocked(self):
        event = self.make_event()
        event.description = "Attempted bulk rewrite"

        with self.assertRaises(AuditLogImmutableError):
            AuditLog.objects.filter(pk=event.pk).update(description="Changed")
        with self.assertRaises(AuditLogImmutableError):
            AuditLog.objects.filter(pk=event.pk).delete()
        with self.assertRaises(AuditLogImmutableError):
            AuditLog.objects.bulk_update([event], ["description"])

        self.assertTrue(AuditLog.objects.filter(pk=event.pk).exists())

    def test_deleting_user_preserves_event_and_sets_user_null(self):
        event = self.make_event()
        self.user.delete()

        event.refresh_from_db()
        self.assertIsNone(event.user)
        self.assertEqual(event.object_id, "STU-1")

    def test_expected_indexes_are_declared(self):
        index_names = {index.name for index in AuditLog._meta.indexes}

        self.assertEqual(
            index_names,
            {
                "audit_created_desc_idx",
                "audit_object_created_idx",
                "audit_action_created_idx",
                "audit_user_created_idx",
            },
        )


class AuditServiceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="manager",
            password="very-secret-password",
            email="manager@example.com",
        )
        cls.branch = Branch.objects.create(
            branch_code="MAIN",
            branch_name="Main Centre",
        )
        cls.category = StudentCategory.objects.create(name="College Student")
        cls.student = Student.objects.create(
            first_name="Anita",
            phone="9876543210",
            category=cls.category,
            branch=cls.branch,
            joining_date=date(2026, 8, 1),
        )
        cls.course = Course.objects.create(
            course_code="DCA",
            name="Diploma in Computer Applications",
            default_fee=Decimal("12500.50"),
            planned_training_hours=Decimal("120.25"),
        )

    def test_snapshot_serializes_foreign_keys_dates_decimals_and_datetimes(self):
        student_data = model_snapshot(self.student)
        course_data = model_snapshot(self.course)

        self.assertEqual(student_data["branch"], self.branch.pk)
        self.assertEqual(student_data["category"], self.category.pk)
        self.assertEqual(student_data["joining_date"], "2026-08-01")
        self.assertEqual(course_data["default_fee"], "12500.50")
        self.assertEqual(course_data["planned_training_hours"], "120.25")
        self.assertEqual(
            course_data["created_at"],
            self.course.created_at.isoformat(),
        )

    def test_snapshot_excludes_secret_and_explicitly_excluded_fields(self):
        user_data = model_snapshot(self.user, exclude={"email"})

        self.assertNotIn("password", user_data)
        self.assertNotIn("email", user_data)
        self.assertEqual(user_data["username"], "manager")

    def test_snapshot_omits_deferred_fields_without_fetching_them(self):
        deferred_course = Course.objects.only("id", "course_code").get(
            pk=self.course.pk
        )

        data = model_snapshot(deferred_course)

        self.assertEqual(data["course_code"], "DCA")
        self.assertNotIn("description", data)
        self.assertNotIn("default_fee", data)

    def test_log_event_derives_object_identity_and_normalizes_payload(self):
        event = log_event(
            action=" update ",
            obj=self.course,
            user=self.user,
            description="  Course fee changed.  ",
            before_data={
                "default_fee": Decimal("12000.00"),
                "password": "must-not-be-recorded",
                "access_token": "must-not-be-recorded",
                "effective_date": date(2026, 8, 1),
            },
            after_data=self.course,
        )

        self.assertEqual(event.action, "UPDATE")
        self.assertEqual(event.object_type, "academics.Course")
        self.assertEqual(event.object_id, str(self.course.pk))
        self.assertEqual(event.description, "Course fee changed.")
        self.assertEqual(event.before_data["default_fee"], "12000.00")
        self.assertEqual(event.before_data["effective_date"], "2026-08-01")
        self.assertNotIn("password", event.before_data)
        self.assertNotIn("access_token", event.before_data)
        self.assertEqual(event.after_data["course_code"], "DCA")

    def test_anonymous_actor_is_stored_as_null(self):
        event = log_event(
            action="SYSTEM_CHECK",
            object_type="core.System",
            object_id="health",
            user=AnonymousUser(),
        )

        self.assertIsNone(event.user)

    def test_service_validates_required_identity_and_payload_types(self):
        with self.assertRaises(ValueError):
            log_event(action="", object_type="core.System", object_id="1")
        with self.assertRaises(ValueError):
            log_event(action="UPDATE", object_id="1")
        with self.assertRaises(ValueError):
            log_event(action="UPDATE", object_type="core.System", object_id="")
        with self.assertRaises(ValueError):
            log_event(
                action="X" * 101,
                object_type="core.System",
                object_id="1",
            )
        with self.assertRaises(TypeError):
            model_snapshot(object())
        with self.assertRaises(TypeError):
            log_event(
                action="UPDATE",
                object_type="core.System",
                object_id="1",
                before_data=["not", "a", "mapping"],
            )
        with self.assertRaises(TypeError):
            log_event(
                action="UPDATE",
                object_type="core.System",
                object_id="1",
                after_data=[],
            )


class AuditAdminTests(TestCase):
    def test_admin_is_strictly_read_only(self):
        model_admin = AuditLogAdmin(AuditLog, admin.site)

        self.assertFalse(model_admin.has_add_permission(request=None))
        self.assertFalse(model_admin.has_change_permission(request=None))
        self.assertFalse(model_admin.has_delete_permission(request=None))
        self.assertEqual(
            set(model_admin.get_readonly_fields(request=None)),
            {field.name for field in AuditLog._meta.concrete_fields},
        )


class AuditViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.actor = user_model.objects.create_user(
            username="reception",
            first_name="Reception",
            password="test-password-123",
        )
        cls.viewer = user_model.objects.create_user(
            username="audit-viewer",
            password="test-password-123",
        )
        cls.unprivileged = user_model.objects.create_user(
            username="ordinary-user",
            password="test-password-123",
        )
        permission = Permission.objects.get(
            content_type__app_label="audit",
            codename="view_auditlog",
        )
        cls.viewer.user_permissions.add(permission)

        cls.student_event = log_event(
            action="CREATE",
            object_type="students.Student",
            object_id="STU-100",
            user=cls.actor,
            description="Created Anita Rao.",
            after_data={"name": "Anita Rao"},
        )
        cls.payment_event = log_event(
            action="VOID",
            object_type="fees.Payment",
            object_id="RCT-9",
            description="Payment voided with approval.",
            before_data={"status": "ACTIVE"},
            after_data={"status": "VOID"},
        )
        for number in range(31):
            log_event(
                action="UPDATE",
                object_type="academics.Course",
                object_id=f"CRS-{number}",
                user=cls.actor,
                description=f"Updated course {number}.",
            )

    def test_anonymous_user_is_redirected_to_login(self):
        for url in (
            reverse("audit:audit_list"),
            reverse("audit:audit_detail", args=(self.student_event.pk,)),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("next=", response.url)

    def test_authenticated_user_without_permission_receives_403(self):
        self.client.force_login(self.unprivileged)

        self.assertEqual(
            self.client.get(reverse("audit:audit_list")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse("audit:audit_detail", args=(self.student_event.pk,))
            ).status_code,
            403,
        )

    def test_viewer_can_read_paginated_list_and_detail(self):
        self.client.force_login(self.viewer)

        list_response = self.client.get(reverse("audit:audit_list"))
        detail_response = self.client.get(
            reverse("audit:audit_detail", args=(self.student_event.pk,))
        )

        self.assertEqual(list_response.status_code, 200)
        self.assertTrue(list_response.context["is_paginated"])
        self.assertEqual(len(list_response.context["audit_logs"]), 30)
        self.assertContains(detail_response, "Created Anita Rao.")
        self.assertEqual(
            detail_response.context["after_json"],
            '{\n  "name": "Anita Rao"\n}',
        )
        self.assertContains(detail_response, "Anita Rao")

    def test_search_and_exact_filters_return_only_matching_event(self):
        self.client.force_login(self.viewer)
        cases = (
            ({"q": "RCT-9"}, self.payment_event),
            ({"action": "VOID"}, self.payment_event),
            ({"object_type": "fees.Payment"}, self.payment_event),
            ({"user": "system", "q": "RCT-9"}, self.payment_event),
            ({"user": str(self.actor.pk), "q": "Anita"}, self.student_event),
        )

        for filters, expected in cases:
            with self.subTest(filters=filters):
                response = self.client.get(reverse("audit:audit_list"), filters)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(list(response.context["audit_logs"]), [expected])

    def test_date_filter_accepts_valid_dates_and_ignores_invalid_dates(self):
        self.client.force_login(self.viewer)
        today = timezone.localdate()

        matching = self.client.get(
            reverse("audit:audit_list"),
            {"date_from": today.isoformat(), "date_to": today.isoformat()},
        )
        future = self.client.get(
            reverse("audit:audit_list"),
            {"date_from": (today + timedelta(days=1)).isoformat()},
        )
        invalid = self.client.get(
            reverse("audit:audit_list"),
            {"date_from": "not-a-date"},
        )

        self.assertEqual(
            matching.context["page_obj"].paginator.count,
            AuditLog.objects.count(),
        )
        self.assertEqual(future.context["page_obj"].paginator.count, 0)
        self.assertEqual(invalid.context["date_from"], "")

    def test_no_mutation_routes_exist(self):
        for name in ("audit_create", "audit_update", "audit_delete"):
            with self.subTest(name=name), self.assertRaises(NoReverseMatch):
                reverse(f"audit:{name}", args=(self.student_event.pk,))
