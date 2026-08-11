from django.conf import settings
from django.db import models


class AuditLogImmutableError(RuntimeError):
    """Raised when normal application code tries to mutate audit history."""


class ImmutableAuditLogQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise AuditLogImmutableError("Audit log entries cannot be updated.")

    def delete(self):
        raise AuditLogImmutableError("Audit log entries cannot be deleted.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise AuditLogImmutableError("Audit log entries cannot be updated.")


class AuditLogManager(models.Manager):
    """Public append-only manager."""

    use_in_migrations = True

    def get_queryset(self):
        return ImmutableAuditLogQuerySet(self.model, using=self._db)


class AuditLogBaseManager(models.Manager):
    """Internal manager used by Django's FK collector for SET_NULL only."""

    use_in_migrations = True


class AuditLog(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    action = models.CharField(max_length=100)
    object_type = models.CharField(max_length=150)
    object_id = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    before_data = models.JSONField(default=dict, blank=True)
    after_data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = AuditLogManager()
    base_records = AuditLogBaseManager()

    class Meta:
        ordering = ("-created_at", "-id")
        base_manager_name = "base_records"
        default_manager_name = "objects"
        indexes = (
            models.Index(fields=("-created_at",), name="audit_created_desc_idx"),
            models.Index(
                fields=("object_type", "object_id", "-created_at"),
                name="audit_object_created_idx",
            ),
            models.Index(
                fields=("action", "-created_at"),
                name="audit_action_created_idx",
            ),
            models.Index(
                fields=("user", "-created_at"),
                name="audit_user_created_idx",
            ),
        )

    def save(self, *args, **kwargs):
        if not self._state.adding or kwargs.get("force_update") or kwargs.get(
            "update_fields"
        ):
            raise AuditLogImmutableError("Audit log entries cannot be updated.")
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise AuditLogImmutableError("Audit log entries cannot be deleted.")

    def __str__(self):
        return f"{self.action}: {self.object_type} {self.object_id}"
