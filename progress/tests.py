from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from academics.models import Course, CourseModule, CourseTopic
from attendance.models import AttendanceRecord, AttendanceSegment
from audit.models import AuditLog
from core.models import Branch
from enrollments.models import Enrollment
from staff.models import Staff
from students.models import Student, StudentCategory

from .models import (
    EnrollmentTopicProgress,
    ProgressDeletionError,
)
from .services import (
    academic_progress_percentage,
    attended_training_hours,
    ensure_enrollment_topic_progress,
    progress_summaries,
    progress_summary,
    training_hours_percentage,
    update_topic_progress,
)


JOIN_DATE = date(2026, 8, 3)


class ProgressFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        cls.branch = Branch.objects.create(
            branch_code="MAIN",
            branch_name="Main branch",
        )
        cls.other_branch = Branch.objects.create(
            branch_code="NORTH",
            branch_name="North branch",
        )
        cls.category = StudentCategory.objects.create(name="College student")
        cls.student = Student.objects.create(
            first_name="Anita",
            last_name="Rao",
            phone="9876543210",
            category=cls.category,
            branch=cls.branch,
            joining_date=JOIN_DATE,
        )
        cls.other_student = Student.objects.create(
            first_name="Rohan",
            last_name="Sen",
            phone="9123456780",
            category=cls.category,
            branch=cls.other_branch,
            joining_date=JOIN_DATE,
        )
        cls.course = Course.objects.create(
            course_code="DCA",
            name="Diploma in Computer Applications",
            planned_training_hours=Decimal("10.00"),
        )
        cls.other_course = Course.objects.create(
            course_code="PY",
            name="Python Programming",
            planned_training_hours=Decimal("5.00"),
        )
        cls.empty_course = Course.objects.create(
            course_code="EMPTY",
            name="Course without syllabus",
        )
        cls.module = CourseModule.objects.create(
            course=cls.course,
            title="Computer fundamentals",
            sequence=1,
        )
        cls.topic_one = CourseTopic.objects.create(
            module=cls.module,
            title="Computer basics",
            sequence=1,
        )
        cls.topic_two = CourseTopic.objects.create(
            module=cls.module,
            title="Operating systems",
            sequence=2,
        )
        cls.inactive_topic = CourseTopic.objects.create(
            module=cls.module,
            title="Retired topic",
            sequence=3,
            is_active=False,
        )
        cls.inactive_module = CourseModule.objects.create(
            course=cls.course,
            title="Retired module",
            sequence=2,
            is_active=False,
        )
        cls.inactive_module_topic = CourseTopic.objects.create(
            module=cls.inactive_module,
            title="Hidden topic",
            sequence=1,
        )
        cls.other_module = CourseModule.objects.create(
            course=cls.other_course,
            title="Python basics",
            sequence=1,
        )
        cls.other_topic = CourseTopic.objects.create(
            module=cls.other_module,
            title="Variables",
            sequence=1,
        )
        cls.trainer = Staff.objects.create(
            staff_code="TR-01",
            first_name="Meera",
            phone="9000000001",
            designation="Trainer",
            joining_date=JOIN_DATE,
            branch=cls.branch,
        )
        cls.other_trainer = Staff.objects.create(
            staff_code="TR-02",
            first_name="Kabir",
            phone="9000000002",
            designation="Trainer",
            joining_date=JOIN_DATE,
            branch=cls.other_branch,
        )
        cls.enrollment = Enrollment.objects.create(
            student=cls.student,
            course=cls.course,
            branch=cls.branch,
            join_date=JOIN_DATE,
            primary_trainer=cls.trainer,
        )
        cls.other_enrollment = Enrollment.objects.create(
            student=cls.other_student,
            course=cls.other_course,
            branch=cls.other_branch,
            join_date=JOIN_DATE,
            primary_trainer=cls.other_trainer,
        )
        cls.empty_enrollment = Enrollment.objects.create(
            student=cls.student,
            course=cls.empty_course,
            branch=cls.branch,
            join_date=JOIN_DATE,
            primary_trainer=cls.trainer,
        )
        cls.actor = get_user_model().objects.create_user(
            username="manager",
            password="test-password-123",
        )

    @staticmethod
    def grant(user, *codenames):
        user.user_permissions.add(
            *Permission.objects.filter(
                content_type__app_label="progress",
                codename__in=codenames,
            )
        )
        for cache_name in ("_perm_cache", "_user_perm_cache", "_group_perm_cache"):
            user.__dict__.pop(cache_name, None)

    @staticmethod
    def aware(year, month, day, hour, minute=0):
        return timezone.make_aware(datetime(year, month, day, hour, minute))

    def create_segment(
        self,
        enrollment,
        *,
        day=4,
        start_hour=9,
        end_hour=11,
        status=AttendanceRecord.Status.PRESENT,
    ):
        record = AttendanceRecord.objects.create(
            enrollment=enrollment,
            date=date(2026, 8, day),
            status=status,
            source=AttendanceRecord.Source.WALK_IN,
        )
        return AttendanceSegment.objects.create(
            attendance_record=record,
            check_in=self.aware(2026, 8, day, start_hour),
            check_out=self.aware(2026, 8, day, end_hour),
            trainer=(
                self.trainer
                if enrollment.branch_id == self.branch.pk
                else self.other_trainer
            ),
        )


class ProgressModelTests(ProgressFixtureMixin, TestCase):
    def test_enrollment_and_topic_are_unique(self):
        EnrollmentTopicProgress.objects.create(
            enrollment=self.enrollment,
            topic=self.topic_one,
        )
        duplicate = EnrollmentTopicProgress(
            enrollment=self.enrollment,
            topic=self.topic_one,
        )
        with self.assertRaises(ValidationError):
            duplicate.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            EnrollmentTopicProgress.objects.create(
                enrollment=self.enrollment,
                topic=self.topic_one,
            )

    def test_topic_must_belong_to_enrolled_course(self):
        progress = EnrollmentTopicProgress(
            enrollment=self.enrollment,
            topic=self.other_topic,
        )
        with self.assertRaises(ValidationError) as raised:
            progress.full_clean()
        self.assertIn("topic", raised.exception.message_dict)

    def test_last_trainer_must_belong_to_enrollment_branch(self):
        progress = EnrollmentTopicProgress(
            enrollment=self.enrollment,
            topic=self.topic_one,
            last_trainer=self.other_trainer,
        )
        with self.assertRaises(ValidationError) as raised:
            progress.full_clean()
        self.assertIn("last_trainer", raised.exception.message_dict)

    def test_status_dates_follow_lifecycle_and_enrollment_date(self):
        invalid_rows = (
            EnrollmentTopicProgress(
                enrollment=self.enrollment,
                topic=self.topic_one,
                status=EnrollmentTopicProgress.Status.NOT_STARTED,
                started_at=JOIN_DATE,
            ),
            EnrollmentTopicProgress(
                enrollment=self.enrollment,
                topic=self.topic_one,
                status=EnrollmentTopicProgress.Status.IN_PROGRESS,
            ),
            EnrollmentTopicProgress(
                enrollment=self.enrollment,
                topic=self.topic_one,
                status=EnrollmentTopicProgress.Status.COMPLETED,
                started_at=JOIN_DATE,
            ),
            EnrollmentTopicProgress(
                enrollment=self.enrollment,
                topic=self.topic_one,
                status=EnrollmentTopicProgress.Status.REVISIT_REQUIRED,
            ),
            EnrollmentTopicProgress(
                enrollment=self.enrollment,
                topic=self.topic_one,
                status=EnrollmentTopicProgress.Status.COMPLETED,
                started_at=date(2026, 8, 5),
                completed_at=date(2026, 8, 4),
            ),
            EnrollmentTopicProgress(
                enrollment=self.enrollment,
                topic=self.topic_one,
                status=EnrollmentTopicProgress.Status.IN_PROGRESS,
                started_at=date(2026, 8, 2),
            ),
        )
        for row in invalid_rows:
            with self.subTest(status=row.status, started=row.started_at):
                with self.assertRaises(ValidationError):
                    row.full_clean()

    def test_progress_history_cannot_be_hard_deleted(self):
        progress = EnrollmentTopicProgress.objects.create(
            enrollment=self.enrollment,
            topic=self.topic_one,
        )
        with self.assertRaises(ProgressDeletionError):
            progress.delete()
        with self.assertRaises(ProgressDeletionError):
            EnrollmentTopicProgress.objects.filter(pk=progress.pk).delete()
        self.assertTrue(EnrollmentTopicProgress.objects.filter(pk=progress.pk).exists())


class ProgressServiceTests(ProgressFixtureMixin, TestCase):
    def test_batch_summaries_use_constant_grouped_queries(self):
        EnrollmentTopicProgress.objects.create(
            enrollment=self.enrollment,
            topic=self.topic_one,
            status=EnrollmentTopicProgress.Status.COMPLETED,
            started_at=JOIN_DATE,
            completed_at=JOIN_DATE,
        )
        self.create_segment(
            self.enrollment,
            day=3,
            start_hour=9,
            end_hour=11,
        )
        enrollments = list(
            Enrollment.objects.select_related("course").filter(
                pk__in=(
                    self.enrollment.pk,
                    self.other_enrollment.pk,
                    self.empty_enrollment.pk,
                )
            )
        )

        with self.assertNumQueries(3):
            summaries = progress_summaries(enrollments)

        self.assertEqual(summaries[self.enrollment.pk].completed_topic_count, 1)
        self.assertEqual(summaries[self.enrollment.pk].active_topic_count, 2)
        self.assertEqual(summaries[self.enrollment.pk].attended_hours, Decimal("2.00"))
        self.assertIsNone(summaries[self.empty_enrollment.pk].academic_percentage)
    def test_ensure_materializes_active_topics_only_and_is_idempotent(self):
        first = ensure_enrollment_topic_progress(self.enrollment)
        second = ensure_enrollment_topic_progress(self.enrollment)

        self.assertSetEqual(
            set(first.values_list("topic_id", flat=True)),
            {self.topic_one.pk, self.topic_two.pk},
        )
        self.assertEqual(second.count(), 2)
        self.assertEqual(
            EnrollmentTopicProgress.objects.filter(enrollment=self.enrollment).count(),
            2,
        )

        historical = EnrollmentTopicProgress.objects.create(
            enrollment=self.enrollment,
            topic=self.inactive_topic,
        )
        ensure_enrollment_topic_progress(self.enrollment)
        self.assertTrue(
            EnrollmentTopicProgress.objects.filter(pk=historical.pk).exists()
        )

    def test_transactional_update_normalizes_dates_and_writes_audit(self):
        progress = update_topic_progress(
            self.enrollment,
            self.topic_one,
            status=EnrollmentTopicProgress.Status.COMPLETED,
            actor=self.actor,
            started_at=date(2026, 8, 4),
            completed_at=date(2026, 8, 5),
            trainer=self.trainer,
            notes="  Confident with the topic.  ",
        )
        self.assertEqual(progress.status, EnrollmentTopicProgress.Status.COMPLETED)
        self.assertEqual(progress.started_at, date(2026, 8, 4))
        self.assertEqual(progress.completed_at, date(2026, 8, 5))
        self.assertEqual(progress.last_trainer, self.trainer)
        self.assertEqual(progress.notes, "Confident with the topic.")

        audit = AuditLog.objects.get(
            action="PROGRESS_UPDATE",
            object_type="progress.EnrollmentTopicProgress",
            object_id=str(progress.pk),
        )
        self.assertEqual(audit.user, self.actor)
        self.assertEqual(audit.before_data["status"], "NOT_STARTED")
        self.assertEqual(audit.after_data["status"], "COMPLETED")
        self.assertEqual(audit.after_data["notes"], "Confident with the topic.")

        reset = update_topic_progress(
            self.enrollment,
            self.topic_one,
            status=EnrollmentTopicProgress.Status.NOT_STARTED,
            actor=self.actor,
        )
        self.assertIsNone(reset.started_at)
        self.assertIsNone(reset.completed_at)

    def test_update_rejects_wrong_course_inactive_topic_and_trainer_branch(self):
        for topic in (self.other_topic, self.inactive_topic):
            with self.subTest(topic=topic.title):
                with self.assertRaises(ValidationError):
                    update_topic_progress(
                        self.enrollment,
                        topic,
                        status=EnrollmentTopicProgress.Status.IN_PROGRESS,
                        actor=self.actor,
                    )
        with self.assertRaises(ValidationError) as raised:
            update_topic_progress(
                self.enrollment,
                self.topic_one,
                status=EnrollmentTopicProgress.Status.IN_PROGRESS,
                actor=self.actor,
                trainer=self.other_trainer,
            )
        self.assertIn("last_trainer", raised.exception.message_dict)
        self.assertFalse(
            EnrollmentTopicProgress.objects.filter(
                enrollment=self.enrollment,
                topic=self.topic_one,
            ).exists()
        )

    def test_academic_percentage_uses_active_topics_and_handles_zero_topics(self):
        self.assertIsNone(academic_progress_percentage(self.empty_enrollment))
        self.assertEqual(
            academic_progress_percentage(self.enrollment),
            Decimal("0.00"),
        )
        update_topic_progress(
            self.enrollment,
            self.topic_one,
            status=EnrollmentTopicProgress.Status.COMPLETED,
            actor=self.actor,
        )
        self.assertEqual(
            academic_progress_percentage(self.enrollment),
            Decimal("50.00"),
        )

        self.topic_two.is_active = False
        self.topic_two.save(update_fields=("is_active",))
        self.assertEqual(
            academic_progress_percentage(self.enrollment),
            Decimal("100.00"),
        )

    def test_attended_hours_count_only_closed_present_or_late_segments(self):
        present = AttendanceRecord.objects.create(
            enrollment=self.enrollment,
            date=date(2026, 8, 4),
            status=AttendanceRecord.Status.PRESENT,
            source=AttendanceRecord.Source.WALK_IN,
        )
        AttendanceSegment.objects.create(
            attendance_record=present,
            check_in=self.aware(2026, 8, 4, 9),
            check_out=self.aware(2026, 8, 4, 10, 30),
            trainer=self.trainer,
        )
        AttendanceSegment.objects.create(
            attendance_record=present,
            check_in=self.aware(2026, 8, 4, 11),
            check_out=self.aware(2026, 8, 4, 12),
            trainer=self.trainer,
        )
        AttendanceSegment.objects.create(
            attendance_record=present,
            check_in=self.aware(2026, 8, 4, 13),
            trainer=self.trainer,
        )
        self.create_segment(
            self.enrollment,
            day=5,
            start_hour=9,
            end_hour=10,
            status=AttendanceRecord.Status.LATE,
        )
        self.create_segment(
            self.enrollment,
            day=6,
            start_hour=9,
            end_hour=11,
            status=AttendanceRecord.Status.ABSENT,
        )

        self.assertEqual(attended_training_hours(self.enrollment), Decimal("3.50"))
        self.assertEqual(training_hours_percentage(self.enrollment), Decimal("35.00"))

    def test_academic_and_training_hours_metrics_are_independent(self):
        for topic in (self.topic_one, self.topic_two):
            update_topic_progress(
                self.enrollment,
                topic,
                status=EnrollmentTopicProgress.Status.COMPLETED,
                actor=self.actor,
            )
        completed_summary = progress_summary(self.enrollment)
        self.assertEqual(completed_summary.academic_percentage, Decimal("100.00"))
        self.assertEqual(completed_summary.attended_hours, Decimal("0.00"))

        attendance_only = Enrollment.objects.create(
            student=self.student,
            course=self.course,
            branch=self.branch,
            join_date=JOIN_DATE,
            primary_trainer=self.trainer,
        )
        self.create_segment(attendance_only, day=7, start_hour=9, end_hour=11)
        hours_summary = progress_summary(attendance_only)
        self.assertEqual(hours_summary.academic_percentage, Decimal("0.00"))
        self.assertEqual(hours_summary.attended_hours, Decimal("2.00"))
        self.assertEqual(hours_summary.training_hours_percentage, Decimal("20.00"))

    def test_hours_percentage_requires_positive_planned_hours(self):
        self.course.planned_training_hours = None
        self.course.save(update_fields=("planned_training_hours",))
        self.create_segment(self.enrollment)
        self.assertEqual(attended_training_hours(self.enrollment), Decimal("2.00"))
        self.assertIsNone(training_hours_percentage(self.enrollment))
        self.assertIsNone(progress_summary(self.enrollment).training_hours_percentage)


class ProgressViewTests(ProgressFixtureMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.user = get_user_model().objects.create_user(
            username="operator",
            password="test-password-123",
        )

    def test_authentication_and_view_permission_are_required(self):
        url = reverse("progress:progress_list")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("next=", response.url)

        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.grant(self.user, "view_enrollmenttopicprogress")
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_list_search_and_filters(self):
        self.grant(self.user, "view_enrollmenttopicprogress")
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("progress:progress_list"),
            {
                "q": "Anita DCA",
                "branch": self.branch.pk,
                "course": self.course.pk,
                "status": Enrollment.Status.ACTIVE,
            },
        )
        self.assertContains(response, self.enrollment.enrollment_code)
        self.assertNotContains(response, self.other_enrollment.enrollment_code)

    def test_operational_user_is_branch_scoped_on_list_detail_and_update(self):
        group = Group.objects.create(name="Trainer")
        self.user.groups.add(group)
        Staff.objects.create(
            staff_code="TR-USER",
            user=self.user,
            first_name="Branch",
            phone="9000099999",
            designation="Trainer",
            joining_date=JOIN_DATE,
            branch=self.branch,
        )
        self.grant(
            self.user,
            "view_enrollmenttopicprogress",
            "change_enrollmenttopicprogress",
        )
        self.client.force_login(self.user)

        list_response = self.client.get(reverse("progress:progress_list"))
        cross_detail = self.client.get(
            reverse("progress:progress_detail", args=(self.other_enrollment.pk,))
        )
        cross_review = self.client.get(
            reverse("progress:completion_review", args=(self.other_enrollment.pk,))
        )
        cross_update = self.client.post(
            reverse(
                "progress:topic_update",
                args=(self.other_enrollment.pk, self.other_topic.pk),
            ),
            {f"topic-{self.other_topic.pk}-status": "COMPLETED"},
        )

        self.assertContains(list_response, self.enrollment.enrollment_code)
        self.assertNotContains(list_response, self.other_enrollment.enrollment_code)
        self.assertEqual(cross_detail.status_code, 404)
        self.assertEqual(cross_review.status_code, 404)
        self.assertEqual(cross_update.status_code, 404)

    def test_unlinked_operational_user_has_empty_scope(self):
        group = Group.objects.create(name="Receptionist")
        self.user.groups.add(group)
        self.grant(self.user, "view_enrollmenttopicprogress")
        self.client.force_login(self.user)

        list_response = self.client.get(reverse("progress:progress_list"))
        detail_response = self.client.get(
            reverse("progress:progress_detail", args=(self.enrollment.pk,))
        )
        self.assertNotContains(list_response, self.enrollment.enrollment_code)
        self.assertEqual(detail_response.status_code, 404)

    def test_detail_materializes_active_topic_hierarchy_and_unique_forms(self):
        self.grant(
            self.user,
            "view_enrollmenttopicprogress",
            "change_enrollmenttopicprogress",
        )
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("progress:progress_detail", args=(self.enrollment.pk,))
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.module.title)
        self.assertContains(response, self.topic_one.title)
        self.assertContains(response, self.topic_two.title)
        self.assertNotContains(response, self.inactive_topic.title)
        self.assertContains(response, f'name="topic-{self.topic_one.pk}-status"')
        self.assertContains(response, f'name="topic-{self.topic_two.pk}-status"')
        self.assertEqual(
            EnrollmentTopicProgress.objects.filter(enrollment=self.enrollment).count(),
            2,
        )

    def test_topic_update_requires_change_permission_and_is_audited(self):
        self.grant(self.user, "view_enrollmenttopicprogress")
        self.client.force_login(self.user)
        url = reverse(
            "progress:topic_update",
            args=(self.enrollment.pk, self.topic_one.pk),
        )
        prefix = f"topic-{self.topic_one.pk}"
        self.assertEqual(
            self.client.post(url, {f"{prefix}-status": "COMPLETED"}).status_code,
            403,
        )

        self.grant(self.user, "change_enrollmenttopicprogress")
        response = self.client.post(
            url,
            {
                f"{prefix}-status": EnrollmentTopicProgress.Status.COMPLETED,
                f"{prefix}-started_at": "2026-08-04",
                f"{prefix}-completed_at": "2026-08-05",
                f"{prefix}-last_trainer": self.trainer.pk,
                f"{prefix}-notes": "Completed from progress page",
            },
        )
        self.assertRedirects(
            response,
            reverse("progress:progress_detail", args=(self.enrollment.pk,)),
        )
        progress = EnrollmentTopicProgress.objects.get(
            enrollment=self.enrollment,
            topic=self.topic_one,
        )
        self.assertEqual(progress.status, EnrollmentTopicProgress.Status.COMPLETED)
        self.assertTrue(
            AuditLog.objects.filter(
                action="PROGRESS_UPDATE",
                object_type="progress.EnrollmentTopicProgress",
                object_id=str(progress.pk),
                user=self.user,
            ).exists()
        )

    def test_topic_update_rejects_trainer_from_another_branch(self):
        self.grant(
            self.user,
            "view_enrollmenttopicprogress",
            "change_enrollmenttopicprogress",
        )
        self.client.force_login(self.user)
        url = reverse(
            "progress:topic_update",
            args=(self.enrollment.pk, self.topic_one.pk),
        )
        prefix = f"topic-{self.topic_one.pk}"
        response = self.client.post(
            url,
            {
                f"{prefix}-status": EnrollmentTopicProgress.Status.COMPLETED,
                f"{prefix}-last_trainer": self.other_trainer.pk,
            },
        )
        self.assertRedirects(
            response,
            reverse("progress:progress_detail", args=(self.enrollment.pk,)),
        )
        progress = EnrollmentTopicProgress.objects.get(
            enrollment=self.enrollment,
            topic=self.topic_one,
        )
        self.assertEqual(progress.status, EnrollmentTopicProgress.Status.NOT_STARTED)
        self.assertFalse(AuditLog.objects.filter(action="PROGRESS_UPDATE").exists())

    def test_completion_review_handles_course_without_topics(self):
        self.grant(self.user, "view_enrollmenttopicprogress")
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("progress:completion_review", args=(self.empty_enrollment.pk,))
        )
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["summary"].academic_percentage)
        self.assertContains(response, "no configured active topics")

    def test_no_hard_delete_route_is_exposed(self):
        with self.assertRaises(NoReverseMatch):
            reverse("progress:progress_delete", args=(self.enrollment.pk,))
