import decimal

import academics.models
import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Course",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "course_code",
                    models.CharField(
                        help_text="Unique code such as DCA or CPP-101.",
                        max_length=30,
                        unique=True,
                        validators=[academics.models.course_code_validator],
                    ),
                ),
                ("name", models.CharField(max_length=150)),
                ("description", models.TextField(blank=True)),
                (
                    "approximate_duration_text",
                    models.CharField(
                        blank=True,
                        help_text="For example, 3 months or 120 hours.",
                        max_length=100,
                        verbose_name="approximate duration",
                    ),
                ),
                (
                    "planned_training_hours",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=8,
                        null=True,
                        validators=[
                            django.core.validators.MinValueValidator(
                                decimal.Decimal("0.00")
                            )
                        ],
                    ),
                ),
                (
                    "default_fee",
                    models.DecimalField(
                        decimal_places=2,
                        default=decimal.Decimal("0.00"),
                        max_digits=12,
                        validators=[
                            django.core.validators.MinValueValidator(
                                decimal.Decimal("0.00")
                            )
                        ],
                    ),
                ),
                ("is_active", models.BooleanField(db_index=True, default=True)),
            ],
            options={
                "ordering": ("name", "course_code"),
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("default_fee__gte", 0)),
                        name="acad_course_fee_nonneg",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("planned_training_hours__isnull", True),
                            ("planned_training_hours__gte", 0),
                            _connector="OR",
                        ),
                        name="acad_course_hours_nonneg",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="CourseModule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("title", models.CharField(max_length=150)),
                ("description", models.TextField(blank=True)),
                (
                    "sequence",
                    models.PositiveIntegerField(
                        default=1,
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                (
                    "course",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="modules",
                        to="academics.course",
                    ),
                ),
            ],
            options={
                "ordering": ("sequence", "id"),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("course", "sequence"),
                        name="acad_mod_course_seq_uniq",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("sequence__gte", 1)),
                        name="acad_mod_sequence_positive",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="CourseTopic",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("title", models.CharField(max_length=150)),
                ("description", models.TextField(blank=True)),
                (
                    "sequence",
                    models.PositiveIntegerField(
                        default=1,
                        validators=[django.core.validators.MinValueValidator(1)],
                    ),
                ),
                (
                    "estimated_hours",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        max_digits=7,
                        null=True,
                        validators=[
                            django.core.validators.MinValueValidator(
                                decimal.Decimal("0.00")
                            )
                        ],
                    ),
                ),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                (
                    "module",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="topics",
                        to="academics.coursemodule",
                    ),
                ),
            ],
            options={
                "ordering": ("sequence", "id"),
                "constraints": [
                    models.UniqueConstraint(
                        fields=("module", "sequence"),
                        name="acad_topic_module_seq_uniq",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("sequence__gte", 1)),
                        name="acad_topic_sequence_positive",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("estimated_hours__isnull", True),
                            ("estimated_hours__gte", 0),
                            _connector="OR",
                        ),
                        name="acad_topic_hours_nonneg",
                    ),
                ],
            },
        ),
    ]
