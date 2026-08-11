from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("enrollments", "0001_initial")]

    operations = [
        migrations.AddIndex(
            model_name="studentschedule",
            index=models.Index(
                fields=["is_active", "day_of_week", "effective_from"],
                name="enr_sched_active_day_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="scheduleexception",
            index=models.Index(
                fields=["is_active", "original_date"],
                name="enr_exc_active_orig_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="scheduleexception",
            index=models.Index(
                fields=["is_active", "target_date"],
                name="enr_exc_active_tgt_idx",
            ),
        ),
    ]

