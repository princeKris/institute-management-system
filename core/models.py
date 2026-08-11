from django.core.validators import RegexValidator
from django.db import models


class TimeStampedModel(models.Model):
    """Shared audit timestamps for first-party domain models."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Branch(TimeStampedModel):
    branch_code = models.CharField(
        max_length=20,
        unique=True,
        validators=[
            RegexValidator(
                regex=r"^[A-Za-z0-9][A-Za-z0-9-]*$",
                message="Use letters, numbers, and hyphens only.",
            )
        ],
    )
    branch_name = models.CharField(max_length=150)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ("branch_name",)
        verbose_name_plural = "branches"

    def __str__(self):
        return f"{self.branch_name} ({self.branch_code})"

    def save(self, *args, **kwargs):
        self.branch_code = self.branch_code.strip().upper()
        self.branch_name = self.branch_name.strip()
        super().save(*args, **kwargs)
