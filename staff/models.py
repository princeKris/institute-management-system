from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, RegexValidator
from django.db import models
from django.urls import reverse

from core.models import Branch, TimeStampedModel


MAX_PHOTO_SIZE = 5 * 1024 * 1024


def validate_photo_size(photo):
    """Reject unexpectedly large uploads before they reach permanent storage."""
    if photo and photo.size > MAX_PHOTO_SIZE:
        raise ValidationError("Photo size must not exceed 5 MB.")


def staff_photo_upload_to(instance, filename):
    """Use an opaque filename rather than trusting an uploaded filename."""
    extension = Path(filename).suffix.lower()
    return f"staff/photos/{uuid4().hex}{extension}"


class Staff(TimeStampedModel):
    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        INACTIVE = "INACTIVE", "Inactive"

    staff_code = models.CharField(
        max_length=30,
        unique=True,
        help_text="Enter a unique code. It will be saved in uppercase.",
        validators=[
            RegexValidator(
                regex=r"^[A-Za-z0-9][A-Za-z0-9/_-]*$",
                message="Use letters, numbers, hyphens, slashes, or underscores only.",
            )
        ],
    )
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="staff_profile",
        help_text="Optional login account for this staff member.",
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    phone = models.CharField(
        max_length=20,
        validators=[
            RegexValidator(
                regex=r"^\+?[0-9][0-9 ()-]{6,19}$",
                message="Enter a valid phone number using 7 to 20 characters.",
            )
        ],
    )
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    designation = models.CharField(max_length=100)
    joining_date = models.DateField()
    qualification = models.CharField(max_length=200, blank=True)
    specialization = models.CharField(max_length=200, blank=True)
    photo = models.ImageField(
        upload_to=staff_photo_upload_to,
        blank=True,
        validators=[
            FileExtensionValidator(allowed_extensions=("jpg", "jpeg", "png", "webp")),
            validate_photo_size,
        ],
        help_text="JPG, PNG, or WebP; maximum 5 MB.",
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="staff_members",
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )

    class Meta:
        ordering = ("staff_code",)
        verbose_name_plural = "staff"

    def __str__(self):
        return f"{self.staff_code} - {self.full_name}"

    @property
    def full_name(self):
        return " ".join(part for part in (self.first_name, self.last_name) if part).strip()

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    def get_absolute_url(self):
        return reverse("staff:staff_detail", kwargs={"pk": self.pk})

    def clean(self):
        super().clean()
        self.first_name = (self.first_name or "").strip()
        self.last_name = (self.last_name or "").strip()
        self.phone = (self.phone or "").strip()
        self.email = (self.email or "").strip().lower()
        self.designation = (self.designation or "").strip()

        if not self.staff_code:
            raise ValidationError({"staff_code": "Staff code is required."})
        if not self.first_name:
            raise ValidationError({"first_name": "First name is required."})
        if not self.designation:
            raise ValidationError({"designation": "Designation is required."})

    def full_clean(
        self,
        exclude=None,
        validate_unique=True,
        validate_constraints=True,
    ):
        self.staff_code = (self.staff_code or "").strip().upper()
        return super().full_clean(
            exclude=exclude,
            validate_unique=validate_unique,
            validate_constraints=validate_constraints,
        )

    def save(self, *args, **kwargs):
        self.staff_code = (self.staff_code or "").strip().upper()
        self.first_name = (self.first_name or "").strip()
        self.last_name = (self.last_name or "").strip()
        self.phone = (self.phone or "").strip()
        self.email = (self.email or "").strip().lower()
        self.designation = (self.designation or "").strip()
        super().save(*args, **kwargs)
