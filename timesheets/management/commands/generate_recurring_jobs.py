"""Preview or generate monthly jobs for the selected calendar year."""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

from timesheets.services.recurring_jobs import (
    generate_recurring_jobs, preview_recurring_jobs, MIN_YEAR, MAX_YEAR,
)


class Command(BaseCommand):
    help = "Preview missing recurring monthly jobs. Pass --apply explicitly to create them."

    def add_arguments(self, parser):
        parser.add_argument("--year", type=int, default=None)
        parser.add_argument("--apply", action="store_true", help="Create missing jobs instead of previewing.")
        parser.add_argument("--expected-database", help="Abort unless connected to this PostgreSQL database.")

    def handle(self, *args, **options):
        year = options["year"] if options["year"] is not None else timezone.localdate().year
        if not MIN_YEAR <= year <= MAX_YEAR:
            raise CommandError("Year must be between 2000 and 2099.")
        expected = options["expected_database"]
        if expected:
            if connection.vendor != "postgresql" or connection.settings_dict["NAME"] != expected:
                raise CommandError("Unexpected database configuration; no recurring jobs created.")
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database()")
                if cursor.fetchone()[0] != expected:
                    raise CommandError("Unexpected connected database; no recurring jobs created.")
        if options["apply"]:
            result = generate_recurring_jobs(year)
            self.stdout.write(self.style.SUCCESS(
                f"{year}: {result['created']} created, {result['skipped']} existing, {result['blocked']} blocked."
            ))
            if result["blocked"]:
                self.stderr.write(self.style.WARNING(
                    "Some jobs were blocked; review the enabled series in the preview."
                ))
        else:
            for candidate in preview_recurring_jobs(year):
                self.stdout.write(f"{candidate.number}: {candidate.description} — {candidate.status}")
            self.stdout.write("DRY RUN: no jobs were created. Use --apply to create missing jobs.")
