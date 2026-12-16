"""Execute due monthly recurring job schedules against an explicit database."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from timesheets.services.automatic_recurring_jobs import process_recurring_jobs


class Command(BaseCommand):
    help = "Process due automatic monthly recurring job schedules."

    def add_arguments(self, parser):
        parser.add_argument("--expected-database", required=True)

    def handle(self, *args, **options):
        expected = options["expected_database"]
        if connection.vendor != "postgresql" or connection.settings_dict["NAME"] != expected:
            raise CommandError("Unexpected database configuration; no jobs created.")
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            if cursor.fetchone()[0] != expected:
                raise CommandError("Unexpected connected database; no jobs created.")
        results = process_recurring_jobs()
        for status, message in results:
            self.stdout.write(f"{status}: {message}")
        if any(status == "failed" for status, _ in results):
            raise CommandError("One or more schedules failed; review output. Due dates retained.")
        self.stdout.write(f"Processed {len(results)} scheduled months.")
