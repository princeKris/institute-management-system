import json

from asgiref.sync import async_to_sync
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group, Permission
from django.http import HttpResponse
from django.test import RequestFactory, TestCase

from .middleware import AuditActorMiddleware, audit_actor, get_current_actor
from .models import AuditLog
from .signals import (
    GROUP_PERMISSIONS_CHANGED,
    USER_CREATED,
    USER_GROUPS_CHANGED,
    USER_PERMISSIONS_CHANGED,
    USER_SECURITY_CHANGED,
)


class AuditActorMiddlewareTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_user(
            username="request-actor",
            password="actor-password",
        )

    def setUp(self):
        self.factory = RequestFactory()

    def test_middleware_exposes_authenticated_actor_only_during_request(self):
        observed = []

        def response(request):
            observed.append(get_current_actor())
            return HttpResponse("ok")

        request = self.factory.get("/")
        request.user = self.actor

        result = AuditActorMiddleware(response)(request)

        self.assertEqual(result.status_code, 200)
        self.assertEqual(observed, [self.actor])
        self.assertIsNone(get_current_actor())

    def test_middleware_resets_context_when_view_raises(self):
        def failing_response(request):
            self.assertEqual(get_current_actor(), self.actor)
            raise RuntimeError("view failed")

        request = self.factory.get("/")
        request.user = self.actor

        with self.assertRaisesMessage(RuntimeError, "view failed"):
            AuditActorMiddleware(failing_response)(request)

        self.assertIsNone(get_current_actor())

    def test_anonymous_request_exposes_no_actor(self):
        observed = []
        request = self.factory.get("/")
        request.user = AnonymousUser()

        AuditActorMiddleware(
            lambda request: observed.append(get_current_actor()) or HttpResponse()
        )(request)

        self.assertEqual(observed, [None])
        self.assertIsNone(get_current_actor())

    def test_nested_actor_context_restores_outer_actor(self):
        second_actor = get_user_model().objects.create_user(
            username="second-actor",
            password="actor-password",
        )

        with audit_actor(self.actor):
            self.assertEqual(get_current_actor(), self.actor)
            with audit_actor(second_actor):
                self.assertEqual(get_current_actor(), second_actor)
            self.assertEqual(get_current_actor(), self.actor)

        self.assertIsNone(get_current_actor())

    def test_async_middleware_keeps_and_resets_actor_context(self):
        observed = []

        async def response(request):
            observed.append(get_current_actor())
            return HttpResponse("ok")

        request = self.factory.get("/")
        request.user = self.actor

        result = async_to_sync(AuditActorMiddleware(response))(request)

        self.assertEqual(result.status_code, 200)
        self.assertEqual(observed, [self.actor])
        self.assertIsNone(get_current_actor())


class UserSecuritySignalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_user(
            username="security-manager",
            password="actor-password",
        )

    def events_for(self, user, action):
        return AuditLog.objects.filter(
            action=action,
            object_type=user._meta.label,
            object_id=str(user.pk),
        )

    def test_user_creation_records_request_actor_without_credentials(self):
        raw_password = "never-store-this-password"

        with audit_actor(self.actor):
            target = get_user_model().objects.create_user(
                username="new-trainer",
                password=raw_password,
                is_staff=True,
            )

        event = self.events_for(target, USER_CREATED).get()
        serialized_event = json.dumps(
            {
                "before": event.before_data,
                "after": event.after_data,
                "description": event.description,
            }
        )
        self.assertEqual(event.user, self.actor)
        self.assertEqual(event.after_data["username"], "new-trainer")
        self.assertTrue(event.after_data["is_staff"])
        self.assertNotIn("password", serialized_event.lower())
        self.assertNotIn(raw_password, serialized_event)

    def test_non_security_user_update_does_not_create_security_event(self):
        target = get_user_model().objects.create_user(
            username="ordinary-edit",
            password="test-password",
        )

        with audit_actor(self.actor):
            target.first_name = "Changed"
            target.save(update_fields=("first_name",))

        self.assertFalse(self.events_for(target, USER_SECURITY_CHANGED).exists())

    def test_security_flag_changes_record_only_changed_flags(self):
        target = get_user_model().objects.create_user(
            username="promoted-user",
            password="test-password",
        )

        with audit_actor(self.actor):
            target.is_active = False
            target.is_staff = True
            target.save(update_fields=("is_active", "is_staff"))

        event = self.events_for(target, USER_SECURITY_CHANGED).get()
        self.assertEqual(event.user, self.actor)
        self.assertEqual(
            event.before_data,
            {"is_active": True, "is_staff": False},
        )
        self.assertEqual(
            event.after_data,
            {"is_active": False, "is_staff": True},
        )
        self.assertNotIn("password", json.dumps(event.after_data).lower())

    def test_system_change_has_no_actor(self):
        target = get_user_model().objects.create_user(
            username="system-created",
            password="test-password",
        )

        event = self.events_for(target, USER_CREATED).get()

        self.assertIsNone(event.user)

    def test_repeated_ready_calls_do_not_duplicate_signal_events(self):
        audit_config = apps.get_app_config("audit")
        audit_config.ready()
        audit_config.ready()
        target = get_user_model().objects.create_user(
            username="single-event-user",
            password="test-password",
        )

        with audit_actor(self.actor):
            target.is_superuser = True
            target.save(update_fields=("is_superuser",))

        self.assertEqual(self.events_for(target, USER_SECURITY_CHANGED).count(), 1)


class AuthMembershipSignalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.actor = get_user_model().objects.create_user(
            username="permission-manager",
            password="actor-password",
        )
        cls.target = get_user_model().objects.create_user(
            username="target-user",
            password="target-password",
        )
        cls.group_one = Group.objects.create(name="Signal Group One")
        cls.group_two = Group.objects.create(name="Signal Group Two")
        cls.permissions = list(
            Permission.objects.select_related("content_type").order_by("pk")[:2]
        )

    def events_for(self, obj, action):
        return AuditLog.objects.filter(
            action=action,
            object_type=obj._meta.label,
            object_id=str(obj.pk),
        )

    def test_user_group_add_remove_and_clear_are_audited(self):
        with audit_actor(self.actor):
            self.target.groups.add(self.group_one, self.group_two)
            self.target.groups.remove(self.group_one)
            self.target.groups.clear()

        events = list(self.events_for(self.target, USER_GROUPS_CHANGED).order_by("id"))
        self.assertEqual(len(events), 3)
        self.assertEqual(
            events[0].after_data["added_group_ids"],
            [self.group_one.pk, self.group_two.pk],
        )
        self.assertEqual(
            events[1].after_data["removed_group_ids"],
            [self.group_one.pk],
        )
        self.assertEqual(
            events[2].after_data["removed_group_ids"],
            [self.group_two.pk],
        )
        self.assertTrue(all(event.user == self.actor for event in events))

    def test_user_permission_add_remove_and_clear_are_audited(self):
        first, second = self.permissions

        with audit_actor(self.actor):
            self.target.user_permissions.add(first, second)
            self.target.user_permissions.remove(first)
            self.target.user_permissions.clear()

        events = list(
            self.events_for(self.target, USER_PERMISSIONS_CHANGED).order_by("id")
        )
        self.assertEqual(len(events), 3)
        self.assertEqual(
            events[0].after_data["added_permission_ids"],
            sorted([first.pk, second.pk]),
        )
        self.assertEqual(events[1].after_data["removed_permission_ids"], [first.pk])
        self.assertEqual(events[2].after_data["removed_permission_ids"], [second.pk])

    def test_group_permission_add_remove_and_clear_are_audited(self):
        first, second = self.permissions

        with audit_actor(self.actor):
            self.group_one.permissions.add(first, second)
            self.group_one.permissions.remove(first)
            self.group_one.permissions.clear()

        events = list(
            self.events_for(self.group_one, GROUP_PERMISSIONS_CHANGED).order_by(
                "id"
            )
        )
        self.assertEqual(len(events), 3)
        self.assertEqual(
            events[0].after_data["added_permission_ids"],
            sorted([first.pk, second.pk]),
        )
        self.assertEqual(events[1].after_data["removed_permission_ids"], [first.pk])
        self.assertEqual(events[2].after_data["removed_permission_ids"], [second.pk])

    def test_reverse_user_group_change_is_audited_for_the_user(self):
        with audit_actor(self.actor):
            self.group_one.user_set.add(self.target)

        event = self.events_for(self.target, USER_GROUPS_CHANGED).get()
        self.assertEqual(event.after_data["added_group_ids"], [self.group_one.pk])

    def test_adding_existing_membership_does_not_duplicate_event(self):
        with audit_actor(self.actor):
            self.target.groups.add(self.group_one)
            self.target.groups.add(self.group_one)

        self.assertEqual(self.events_for(self.target, USER_GROUPS_CHANGED).count(), 1)
