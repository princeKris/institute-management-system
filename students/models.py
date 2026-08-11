import secrets
from pathlib import Path
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, RegexValidator
from django.db import IntegrityError, models, router, transaction
from django.urls import reverse
from django.utils import timezone

from core.models import Branch, TimeStampedModel


MAX_PHOTO_SIZE = 5 * 1024 * 1024
STUDENT_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
STUDENT_CODE_ATTEMPTS = 20


phone_validator = RegexValidator(
    regex=r"^\+?[0-9][0-9 ()-]{6,19}$",
    message="Enter a valid phone number using 7 to 20 digits and common separators.",
)


def validate_photo_size(photo):
    """Reject unexpectedly large uploads before they reach permanent storage."""
    if photo and photo.size > MAX_PHOTO_SIZE:
        raise ValidationError("Photo size cannot exceed 5 MB.")


def validate_photo_content_type(photo):
    """Validate browser-supplied MIME information when it is available.

    Django's ImageField form performs the authoritative Pillow image-content
    validation. This validator adds an early, useful error for uploaded files.
    Existing FieldFile instances do not expose ``content_type`` and are skipped.
    """
    content_type = getattr(photo, "content_type", None)
    if not content_type:
        content_type = getattr(getattr(photo, "file", None), "content_type", None)
    allowed_types = {"image/jpeg", "image/png", "image/webp"}
    if content_type and content_type.lower() not in allowed_types:
        raise ValidationError("Upload a JPEG, PNG, or WebP image.")


def generate_student_code():
    year = timezone.localdate().year
    suffix = "".join(secrets.choice(STUDENT_CODE_ALPHABET) for _ in range(4))
    return f"IMM-{year}-{suffix}"


def student_photo_upload_to(instance, filename):
    """Keep user-provided filenames out of the media path."""
    extension = Path(filename).suffix.lower()
    return f"students/photos/{uuid4().hex}{extension}"


class StudentCategory(TimeStampedModel):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ("name",)
        verbose_name_plural = "student categories"

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        self.name = " ".join((self.name or "").split())
        if not self.name:
            raise ValidationError({"name": "Category name cannot be blank."})

    def save(self, *args, **kwargs):
        self.name = " ".join((self.name or "").split())
        return super().save(*args, **kwargs)


class Student(TimeStampedModel):
    class Gender(models.TextChoices):
        MALE = "MALE", "Male"
        FEMALE = "FEMALE", "Female"
        OTHER = "OTHER", "Other"
        PREFER_NOT_TO_SAY = "UNDISCLOSED", "Prefer not to say"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        INACTIVE = "INACTIVE", "Inactive"
        COMPLETED = "COMPLETED", "Completed"
        ARCHIVED = "ARCHIVED", "Archived"

    student_code = models.CharField(
        max_length=20,
        unique=True,
        editable=False,
        blank=True,
    )
    reference_number = models.CharField(max_length=50, blank=True, db_index=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=12, choices=Gender.choices, blank=True)
    phone = models.CharField(max_length=20, validators=[phone_validator], db_index=True)
    alternate_phone = models.CharField(
        max_length=20,
        blank=True,
        validators=[phone_validator],
    )
    email = models.EmailField(blank=True)
    address_line_1 = models.CharField(max_length=255, blank=True)
    address_line_2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    pincode = models.CharField(max_length=12, blank=True)
    category = models.ForeignKey(
        StudentCategory,
        on_delete=models.PROTECT,
        related_name="students",
    )
    qualification = models.CharField(max_length=150, blank=True)
    institution_name = models.CharField(max_length=200, blank=True)
    company_name = models.CharField(max_length=200, blank=True)
    occupation = models.CharField(max_length=150, blank=True)
    guardian_name = models.CharField(max_length=150, blank=True)
    guardian_phone = models.CharField(
        max_length=20,
        blank=True,
        validators=[phone_validator],
    )
    photo = models.ImageField(
        upload_to=student_photo_upload_to,
        blank=True,
        validators=[
            FileExtensionValidator(allowed_extensions=("jpg", "jpeg", "png", "webp")),
            validate_photo_size,
            validate_photo_content_type,
        ],
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        related_name="students",
    )
    joining_date = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ("last_name", "first_name", "student_code")
        indexes = [
            models.Index(fields=("branch", "status"), name="student_branch_status_idx"),
            models.Index(fields=("category", "status"), name="student_cat_status_idx"),
            models.Index(fields=("last_name", "first_name"), name="student_name_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    status__in=("ACTIVE", "INACTIVE", "COMPLETED", "ARCHIVED")
                ),
                name="student_valid_status",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(gender="")
                    | models.Q(gender__in=("MALE", "FEMALE", "OTHER", "UNDISCLOSED"))
                ),
                name="student_valid_gender",
            ),
        ]

    def __str__(self):
        return f"{self.student_code} - {self.full_name}"

    @property
    def full_name(self):
        return " ".join(part for part in (self.first_name, self.last_name) if part).strip()

    @property
    def is_active(self):
        return self.status == self.Status.ACTIVE

    def get_absolute_url(self):
        return reverse("students:student_detail", kwargs={"pk": self.pk})

    def clean(self):
        super().clean()
        self.first_name = " ".join((self.first_name or "").split())
        self.last_name = " ".join((self.last_name or "").split())
        self.reference_number = (self.reference_number or "").strip()
        self.phone = (self.phone or "").strip()
        self.alternate_phone = (self.alternate_phone or "").strip()
        self.guardian_phone = (self.guardian_phone or "").strip()

        errors = {}
        if not self.first_name:
            errors["first_name"] = "First name cannot be blank."
        if self.date_of_birth and self.date_of_birth > timezone.localdate():
            errors["date_of_birth"] = "Date of birth cannot be in the future."
        if (
            self.date_of_birth
            and self.joining_date
            and self.joining_date < self.date_of_birth
        ):
            errors["joining_date"] = "Joining date cannot be before the date of birth."
        if (
            self.pk
            and self.status == self.Status.COMPLETED
            and self.enrollments.filter(status__in=("ACTIVE", "ON_HOLD")).exists()
        ):
            errors["status"] = (
                "This student still has an active or on-hold course enrollment. "
                "Complete or close those enrollments before completing the student record."
            )
        if errors:
            raise ValidationError(errors)

    def _normalise_text_fields(self):
        self.first_name = " ".join((self.first_name or "").split())
        self.last_name = " ".join((self.last_name or "").split())
        self.reference_number = (self.reference_number or "").strip()
        self.phone = (self.phone or "").strip()
        self.alternate_phone = (self.alternate_phone or "").strip()
        self.guardian_phone = (self.guardian_phone or "").strip()

    def save(self, *args, **kwargs):
        self._normalise_text_fields()
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)

        if self.pk:
            original_code = (
                type(self)
                ._default_manager.using(using)
                .filter(pk=self.pk)
                .values_list("student_code", flat=True)
                .first()
            )
            if original_code and self.student_code != original_code:
                raise ValidationError(
                    {"student_code": "A generated student code cannot be changed."}
                )

        if self.student_code:
            self.student_code = self.student_code.strip().upper()
            return super().save(*args, **kwargs)

        last_collision = None
        for _ in range(STUDENT_CODE_ATTEMPTS):
            self.student_code = generate_student_code()
            try:
                with transaction.atomic(using=using):
                    return super().save(*args, **kwargs)
            except IntegrityError as error:
                collision = (
                    type(self)
                    ._default_manager.using(using)
                    .filter(student_code=self.student_code)
                    .exists()
                )
                if not collision:
                    raise
                last_collision = error
                self.student_code = ""

        raise RuntimeError(
            "Could not allocate a unique student code after repeated attempts."
        ) from last_collision
