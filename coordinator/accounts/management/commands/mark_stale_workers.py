from django.core.management.base import BaseCommand
from scheduler.services import recover_offline_worker_tasks

from accounts.liveness import mark_stale_workers


class Command(BaseCommand):
    help = "Detect stale workers and recover their unfinished tasks."

    def handle(self, *args, **options):
        workers_count = mark_stale_workers()
        tasks_count = recover_offline_worker_tasks()

        self.stdout.write(
            self.style.SUCCESS(
                f"Marked {workers_count} stale worker(s) offline. "
                f"Recovered {tasks_count} task lease(s)."
            )
        )
