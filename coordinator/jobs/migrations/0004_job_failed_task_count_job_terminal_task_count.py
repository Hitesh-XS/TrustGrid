
from django.db import migrations, models
from django.db.models import Count, Q


def backfill_job_task_counters(apps, schema_editor):
    Job = apps.get_model("jobs", "Job")
    Task = apps.get_model("jobs", "Task")

    database = schema_editor.connection.alias

    task_counts = (
        Task.objects.using(database)
        .values("job_id")
        .annotate(
            terminal_count=Count(
                "id",
                filter=Q(status__in=["complete", "failed"]),
            ),
            failed_count=Count(
                "id",
                filter=Q(status="failed"),
            ),
        )
        .iterator()
    )

    for counts in task_counts:
        Job.objects.using(database).filter(
            pk=counts["job_id"],
        ).update(
            terminal_task_count=counts["terminal_count"],
            failed_task_count=counts["failed_count"],
        )


class Migration(migrations.Migration):

    dependencies = [
        ("jobs", "0003_task_attempt_count"),
    ]

    operations = [
        migrations.AddField(
            model_name="job",
            name="failed_task_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="job",
            name="terminal_task_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(
            backfill_job_task_counters,
            migrations.RunPython.noop,
        ),
    ]
