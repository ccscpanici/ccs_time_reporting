from datetime import date
from django.core.exceptions import ValidationError
from django.core.management import call_command, CommandError
from django.test import TestCase
from timesheets.models import Customer, Job, RecurringJobSeries
from timesheets.services.automatic_recurring_jobs import process_recurring_jobs


class AutomaticRecurringJobsTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(name="Automatic customer")
        self.series = RecurringJobSeries.objects.create(prefix="ABC", customer=self.customer, description="Support {month} {year}", enabled=True, auto_generate=True, auto_generate_date=date(2027, 1, 1))

    def test_due_and_repeat(self):
        self.assertEqual(process_recurring_jobs(date(2026, 12, 31)), [])
        self.assertEqual(process_recurring_jobs(date(2027, 1, 1))[0][0], "success")
        self.series.refresh_from_db()
        self.assertEqual(self.series.auto_generate_date, date(2027, 2, 1))
        self.assertEqual(self.series.last_generation_status, "success")
        self.assertIsNotNone(self.series.last_auto_generation)
        self.assertEqual(Job.objects.get().job_number, "ABC2701")
        self.assertEqual(process_recurring_jobs(date(2027, 1, 1)), [])

    def test_catchup_and_existing(self):
        Job.objects.create(job_number="abc2701", description="Keep me", active=False)
        process_recurring_jobs(date(2027, 3, 5))
        self.assertEqual(Job.objects.count(), 3)
        self.assertEqual(Job.objects.get(job_number="abc2701").description, "Keep me")
        self.series.refresh_from_db()
        self.assertEqual(self.series.auto_generate_date, date(2027, 4, 1))

    def test_blocked_and_retry(self):
        self.customer.active = False
        self.customer.save()
        self.assertEqual(process_recurring_jobs(date(2027, 1, 1))[0][0], "failed")
        self.series.refresh_from_db()
        self.assertEqual(self.series.auto_generate_date, date(2027, 1, 1))
        self.assertEqual(self.series.last_generation_status, "failed")
        self.assertFalse(Job.objects.exists())
        self.customer.active = True
        self.customer.save()
        process_recurring_jobs(date(2027, 1, 2))
        self.assertEqual(Job.objects.count(), 1)

    def test_disabled(self):
        for enabled, auto in [(False, True), (True, False)]:
            RecurringJobSeries.objects.filter(pk=self.series.pk).update(enabled=enabled, auto_generate=auto)
            self.assertEqual(process_recurring_jobs(date(2027, 1, 1)), [])
        self.assertFalse(Job.objects.exists())

    def test_year_rollover(self):
        RecurringJobSeries.objects.filter(pk=self.series.pk).update(auto_generate_date=date(2027, 12, 1))
        process_recurring_jobs(date(2028, 1, 1))
        self.assertEqual(set(Job.objects.values_list("job_number", flat=True)), {"ABC2712", "ABC2801"})
        self.series.refresh_from_db()
        self.assertEqual(self.series.auto_generate_date, date(2028, 2, 1))

    def test_validation_and_database_guard(self):
        for due in [None, date(2027, 1, 2), date(2100, 1, 1)]:
            self.series.auto_generate_date = due
            with self.assertRaises(ValidationError):
                self.series.full_clean()
        with self.assertRaises(CommandError):
            call_command("process_recurring_jobs", expected_database="wrong_database")
        self.assertFalse(Job.objects.exists())
