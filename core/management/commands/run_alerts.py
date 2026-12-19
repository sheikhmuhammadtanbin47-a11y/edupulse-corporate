from django.core.management.base import BaseCommand

from core.alerts import generate_alerts


class Command(BaseCommand):
    help = "Auto-complete finished sessions, refresh progress, generate alerts"

    def handle(self, *args, **options):
        new = generate_alerts()
        self.stdout.write(f"Created {len(new)} new alert(s).")
        for alert in new:
            self.stdout.write("- " + alert.message)
