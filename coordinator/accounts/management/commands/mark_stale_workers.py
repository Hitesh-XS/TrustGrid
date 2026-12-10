
from django.core.management.base import BaseCommand

from accounts.liveness import mark_stale_workers


class Command(BaseCommand):
    help = "Mark workers offline when their heartbeat becomes stale."

    def handle(self, *args, **options):
        count = mark_stale_workers()

        self.stdout.write(
            self.style.SUCCESS(
                f"Marked {count} stale worker(s) offline."
            )
        )
