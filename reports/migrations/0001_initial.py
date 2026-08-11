# Generated manually for the permission-only report access model.

from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="ReportAccess",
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
            ],
            options={
                "verbose_name": "report access",
                "verbose_name_plural": "report access",
                "permissions": (
                    ("view_student_reports", "Can view student reports"),
                    ("view_attendance_reports", "Can view attendance reports"),
                    ("view_progress_reports", "Can view progress reports"),
                    ("view_fee_reports", "Can view fee reports"),
                ),
                "managed": False,
                "default_permissions": (),
            },
        ),
    ]
