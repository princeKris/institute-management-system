from decimal import Decimal

from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.urls import reverse

from core.models import TimeStampedModel


course_code_validator = RegexValidator(
    regex=r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
    message=(
        "Use letters, numbers, periods, underscores, or hyphens; "
        "the code must start with a letter or number."
    ),
)


class Course(TimeStampedModel):
    course_code = models.CharField(
        max_length=30,
        unique=True,
        validators=[course_code_validator],
        help_text="Unique code such as DCA or CPP-101.",
    )
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    approximate_duration_text = models.CharField(
        "approximate duration",
        max_length=100,
        blank=True,
        help_text="For example, 3 months or 120 hours.",
    )
    planned_training_hours = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    default_fee = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ("name", "course_code")
        constraints = (
            models.CheckConstraint(
                condition=Q(default_fee__gte=0),
                name="acad_course_fee_nonneg",
            ),
            models.CheckConstraint(
                condition=(
                    Q(planned_training_hours__isnull=True)
                    | Q(planned_training_hours__gte=0)
                ),
                name="acad_course_hours_nonneg",
            ),
        )

    @staticmethod
    def normalize_course_code(value):
        return str(value or "").strip().upper()

    def full_clean(
        self,
        exclude=None,
        validate_unique=True,
        validate_constraints=True,
    ):
        self.course_code = self.normalize_course_code(self.course_code)
        return super().full_clean(
            exclude=exclude,
            validate_unique=validate_unique,
            validate_constraints=validate_constraints,
        )

    def save(self, *args, **kwargs):
        self.course_code = self.normalize_course_code(self.course_code)
        return super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("academics:course_detail", kwargs={"pk": self.pk})

    def __str__(self):
        return f"{self.course_code} - {self.name}"


class CourseModule(TimeStampedModel):
    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="modules",
    )
    title = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    sequence = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ("sequence", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("course", "sequence"),
                name="acad_mod_course_seq_uniq",
            ),
            models.CheckConstraint(
                condition=Q(sequence__gte=1),
                name="acad_mod_sequence_positive",
            ),
        )

    def __str__(self):
        return f"{self.course.course_code} / {self.sequence}. {self.title}"


class CourseTopic(TimeStampedModel):
    module = models.ForeignKey(
        CourseModule,
        on_delete=models.PROTECT,
        related_name="topics",
    )
    title = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    sequence = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )
    estimated_hours = models.DecimalField(
        max_digits=7,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ("sequence", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("module", "sequence"),
                name="acad_topic_module_seq_uniq",
            ),
            models.CheckConstraint(
                condition=Q(sequence__gte=1),
                name="acad_topic_sequence_positive",
            ),
            models.CheckConstraint(
                condition=Q(estimated_hours__isnull=True) | Q(estimated_hours__gte=0),
                name="acad_topic_hours_nonneg",
            ),
        )

    @property
    def course(self):
        return self.module.course

    def __str__(self):
        return f"{self.module} / {self.sequence}. {self.title}"
