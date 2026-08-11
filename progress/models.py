from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from academics.models import CourseTopic
from core.models import TimeStampedModel
from enrollments.models import Enrollment
from staff.models import Staff


class ProgressDeletionError(RuntimeError):
    """Raised when application code attempts to erase syllabus history."""


class ProgressQuerySet(models.QuerySet):
    def delete(self):
        raise ProgressDeletionError(
            "Topic progress cannot be deleted; reset its status instead."
        )


class EnrollmentTopicProgress(TimeStampedModel):
    class Status(models.TextChoices):
        NOT_STARTED = "NOT_STARTED", "Not started"
        IN_PROGRESS = "IN_PROGRESS", "In progress"
        COMPLETED = "COMPLETED", "Completed"
        REVISIT_REQUIRED = "REVISIT_REQUIRED", "Revisit required"

    enrollment = models.ForeignKey(
        Enrollment,
        on_delete=models.PROTECT,
        related_name="topic_progress",
    )
    topic = models.ForeignKey(
        CourseTopic,
        on_delete=models.PROTECT,
        related_name="enrollment_progress",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.NOT_STARTED,
        db_index=True,
    )
    started_at = models.DateField(null=True, blank=True)
    completed_at = models.DateField(null=True, blank=True)
    last_trainer = models.ForeignKey(
        Staff,
        on_delete=models.SET_NULL,
        related_name="topic_progress_updates",
        null=True,
        blank=True,
    )
    notes = models.TextField(blank=True)

    objects = ProgressQuerySet.as_manager()

    class Meta:
        ordering = (
            "topic__module__sequence",
            "topic__sequence",
            "topic__id",
        )
        constraints = (
            models.UniqueConstraint(
                fields=("enrollment", "topic"),
                name="prg_enrollment_topic_uniq",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="NOT_STARTED",
                        started_at__isnull=True,
                        completed_at__isnull=True,
                    )
                    | Q(
                        status="IN_PROGRESS",
                        started_at__isnull=False,
                        completed_at__isnull=True,
                    )
                    | Q(
                        status="COMPLETED",
                        started_at__isnull=False,
                        completed_at__isnull=False,
                    )
                    | Q(
                        status="REVISIT_REQUIRED",
                        started_at__isnull=False,
                    )
                ),
                name="prg_valid_status_dates",
            ),
            models.CheckConstraint(
                condition=(
                    Q(completed_at__isnull=True)
                    | Q(completed_at__gte=F("started_at"))
                ),
                name="prg_completion_after_start",
            ),
        )
        indexes = (
            models.Index(
                fields=("enrollment", "status"),
                name="prg_enrollment_status_idx",
            ),
        )

    def __str__(self):
        return (
            f"{self.enrollment.enrollment_code} - {self.topic.title} "
            f"({self.get_status_display()})"
        )

    def clean(self):
        super().clean()
        errors = {}
        if self.enrollment_id and self.topic_id:
            if self.topic.module.course_id != self.enrollment.course_id:
                errors["topic"] = "Topic must belong to the enrollment's course."
        if self.last_trainer_id and self.enrollment_id:
            if self.last_trainer.branch_id != self.enrollment.branch_id:
                errors["last_trainer"] = (
                    "Trainer and enrollment must belong to the same branch."
                )

        if self.status == self.Status.NOT_STARTED:
            if self.started_at or self.completed_at:
                errors["status"] = "Not-started progress cannot have lifecycle dates."
        elif self.status == self.Status.IN_PROGRESS:
            if not self.started_at:
                errors["started_at"] = "Start date is required for in-progress work."
            if self.completed_at:
                errors["completed_at"] = (
                    "In-progress work cannot have a completion date."
                )
        elif self.status == self.Status.COMPLETED:
            if not self.started_at:
                errors["started_at"] = "Start date is required for completed work."
            if not self.completed_at:
                errors["completed_at"] = "Completion date is required."
        elif self.status == self.Status.REVISIT_REQUIRED and not self.started_at:
            errors["started_at"] = "Start date is required when revisit is needed."

        if self.started_at and self.enrollment_id:
            if self.started_at < self.enrollment.join_date:
                errors["started_at"] = (
                    "Start date cannot be before enrollment joining date."
                )
        if self.completed_at:
            if self.started_at and self.completed_at < self.started_at:
                errors["completed_at"] = (
                    "Completion date cannot be before the start date."
                )
            if self.enrollment_id and self.completed_at < self.enrollment.join_date:
                errors["completed_at"] = (
                    "Completion date cannot be before enrollment joining date."
                )
        if errors:
            raise ValidationError(errors)
        self.notes = (self.notes or "").strip()

    def save(self, *args, **kwargs):
        self.notes = (self.notes or "").strip()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ProgressDeletionError(
            "Topic progress cannot be deleted; reset its status instead."
        )
