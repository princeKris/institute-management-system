# Generated for the first Institute Management System milestone.

import django.core.validators
import django.db.models.deletion
import staff.models
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = [
        ("core", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Staff",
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
                    "staff_code",
                    models.CharField(
                        help_text="Enter a unique code. It will be saved in uppercase.",
                        max_length=30,
                        unique=True,
                        validators=[
                            django.core.validators.RegexValidator(
                                message="Use letters, numbers, hyphens, slashes, or underscores only.",
                                regex="^[A-Za-z0-9][A-Za-z0-9/_-]*$",
                            )
                        ],
                    ),
                ),
                ("first_name", models.CharField(max_length=100)),
                ("last_name", models.CharField(blank=True, max_length=100)),
                (
                    "phone",
                    models.CharField(
                        max_length=20,
                        validators=[
                            django.core.validators.RegexValidator(
                                message="Enter a valid phone number using 7 to 20 characters.",
                                regex="^\\+?[0-9][0-9 ()-]{6,19}$",
                            )
                        ],
                    ),
                ),
                ("email", models.EmailField(blank=True, max_length=254)),
                ("address", models.TextField(blank=True)),
                ("designation", models.CharField(max_length=100)),
                ("joining_date", models.DateField()),
                ("qualification", models.CharField(blank=True, max_length=200)),
                ("specialization", models.CharField(blank=True, max_length=200)),
                (
                    "photo",
                    models.ImageField(
                        blank=True,
                        help_text="JPG, PNG, or WebP; maximum 5 MB.",
                        upload_to=staff.models.staff_photo_upload_to,
                        validators=[
                            django.core.validators.FileExtensionValidator(
                                allowed_extensions=("jpg", "jpeg", "png", "webp")
                            ),
                            staff.models.validate_photo_size,
                        ],
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[("ACTIVE", "Active"), ("INACTIVE", "Inactive")],
                        db_index=True,
                        default="ACTIVE",
                        max_length=10,
                    ),
                ),
                (
                    "branch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="staff_members",
                        to="core.branch",
                    ),
                ),
                (
                    "user",
                    models.OneToOneField(
                        blank=True,
                        help_text="Optional login account for this staff member.",
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="staff_profile",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"verbose_name_plural": "staff", "ordering": ("staff_code",)},
        )
    ]
