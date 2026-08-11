from django.db import models


class ReportAccess(models.Model):
    """Permission anchor for report screens; this model has no database table."""

    class Meta:
        managed = False
        default_permissions = ()
        permissions = (
            ("view_student_reports", "Can view student reports"),
            ("view_attendance_reports", "Can view attendance reports"),
            ("view_progress_reports", "Can view progress reports"),
            ("view_fee_reports", "Can view fee reports"),
        )
        verbose_name = "report access"
        verbose_name_plural = "report access"
