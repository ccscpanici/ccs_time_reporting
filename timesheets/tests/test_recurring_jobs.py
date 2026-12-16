"""Recurring support job preview, generation and authorization regression tests."""

from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command, CommandError
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from timesheets.models import Customer, Job, RecurringJobSeries
from timesheets.services.recurring_jobs import (
    generate_recurring_jobs, preview_recurring_jobs, recurring_job_number,
)


class RecurringJobsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.customer = Customer.objects.create(name="Saputo Cheese Lena")
        cls.series = RecurringJobSeries.objects.create(
            prefix="SCL", customer=cls.customer, description="Support — {month} {year}",
            enabled=True, work_type="Controls", job_type="Support", location="Lena",
        )
        cls.disabled = RecurringJobSeries.objects.create(
            prefix="DSC", customer=cls.customer, description="Disabled", enabled=False,
        )

    def test_number_format_and_normalization(self):
        self.assertEqual(recurring_job_number("scl", 2026, 10), "SCL2610")
        self.assertEqual(recurring_job_number("SCL", 2027, 1), "SCL2701")
        with self.assertRaises(ValueError):
            recurring_job_number("SCL", 2100, 1)
        with self.assertRaises(ValueError):
            recurring_job_number("SCL", 2027, 13)
        invalid = RecurringJobSeries(prefix="NOT1", customer=self.customer, description="bad")
        with self.assertRaises(ValidationError):
            invalid.full_clean()

    def test_preview_has_twelve_rows_and_no_writes(self):
        candidates = preview_recurring_jobs(2027)
        self.assertEqual(len(candidates), 12)
        self.assertEqual([c.number for c in candidates], [f"SCL27{month:02}" for month in range(1, 13)])
        self.assertEqual(candidates[0].description, "Support — January 2027")
        self.assertEqual(Job.objects.count(), 0)

    def test_generate_preserves_existing_jobs_and_repeats_safely(self):
        existing = Job.objects.create(
            job_number="SCL2701", customer=self.customer,
            description="Historical description", job_status=Job.STATUS_INVOICED,
            customer_po="PO-321", active=False,
        )
        distinct_case = Job.objects.create(job_number="scl2702", description="Manual lower-case")
        original = Job.objects.filter(pk__in=[existing.pk, distinct_case.pk]).order_by("pk").values()
        fingerprint = list(original)
        result = generate_recurring_jobs(2027)
        self.assertEqual(result, {"created": 10, "skipped": 2, "blocked": 0})
        self.assertEqual(list(Job.objects.filter(pk__in=[existing.pk, distinct_case.pk]).order_by("pk").values()), fingerprint)
        self.assertEqual(Job.objects.count(), 12)
        new = Job.objects.get(job_number="SCL2703")
        self.assertEqual(new.description, "Support — March 2027")
        self.assertEqual(new.customer, self.customer)
        self.assertEqual((new.year, new.job_month), (2027, 3))
        self.assertEqual(new.job_status, Job.STATUS_ACTIVE)
        self.assertTrue(new.active)
        self.assertEqual(new.work_type, "Controls")
        self.assertFalse(Job.objects.filter(job_number__startswith="DSC").exists())
        self.assertEqual(generate_recurring_jobs(2027), {"created": 0, "skipped": 12, "blocked": 0})
        self.assertEqual(Job.objects.count(), 12)

    def test_inactive_customer_blocks_new_jobs(self):
        self.customer.active = False
        self.customer.save(update_fields=["active"])
        self.assertEqual(generate_recurring_jobs(2027), {"created": 0, "skipped": 0, "blocked": 12})
        self.assertEqual(Job.objects.count(), 0)

    def test_expected_database_safety_guard(self):
        with self.assertRaises(CommandError):
            call_command("generate_recurring_jobs", year=2027, apply=True, expected_database="ccs_time_reporting")
        self.assertFalse(Job.objects.exists())

    def test_management_command_is_dry_run_by_default(self):
        out = StringIO()
        call_command("generate_recurring_jobs", year=2027, stdout=out)
        self.assertIn("DRY RUN", out.getvalue())
        self.assertEqual(Job.objects.count(), 0)
        call_command("generate_recurring_jobs", year=2027, apply=True, stdout=out)
        self.assertEqual(Job.objects.count(), 12)


class RecurringJobViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.employee = User.objects.create_user(username="ordinary")
        cls.supervisor = User.objects.create_user(username="supervisor")
        cls.manager = User.objects.create_user(username="manager")
        cls.admin = User.objects.create_superuser(username="recurring-admin", password="test")
        cls.supervisor.groups.add(Group.objects.get_or_create(name="Supervisors")[0])
        cls.manager.groups.add(Group.objects.get_or_create(name="Management Staff")[0])
        customer = Customer.objects.create(name="Customer")
        RecurringJobSeries.objects.create(prefix="ABC", customer=customer, description="Support", enabled=True)

    def test_anonymous_employee_and_supervisor_cannot_generate(self):
        url = reverse("recurring_jobs")
        self.assertEqual(self.client.get(url).status_code, 302)
        for user in [self.employee, self.supervisor]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, {"year": "2027", "confirm": "yes"}).status_code, 403)
        self.assertFalse(Job.objects.exists())

    def test_management_preview_and_confirmed_post(self):
        self.client.force_login(self.manager)
        url = reverse("recurring_jobs")
        preview = self.client.get(url, {"year": 2027})
        self.assertContains(preview, "ABC2701")
        self.assertFalse(Job.objects.exists())
        self.assertEqual(self.client.post(url, {"year": "2027"}).status_code, 400)
        self.assertFalse(Job.objects.exists())
        response = self.client.post(url, {"year": "2027", "confirm": "yes", "preview_token": preview.context["preview_token"]})
        self.assertRedirects(response, url + "?year=2027")
        self.assertEqual(Job.objects.count(), 12)
        self.assertContains(self.client.get(url, {"year": 2027}), "Already exists")

    def test_stale_or_missing_preview_cannot_create_jobs(self):
        self.client.force_login(self.manager)
        url = reverse("recurring_jobs")
        preview = self.client.get(url, {"year": 2027})
        token = preview.context["preview_token"]
        RecurringJobSeries.objects.filter(prefix="ABC").update(description="Changed")
        self.client.post(url, {"year": "2027", "confirm": "yes", "preview_token": token})
        self.assertFalse(Job.objects.exists())
        self.client.post(url, {"year": "2027", "confirm": "yes"})
        self.assertFalse(Job.objects.exists())

    def test_admin_can_configure_series(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("recurring_jobs")), "Configure Series")
        self.assertEqual(self.client.get(reverse("admin:timesheets_recurringjobseries_changelist")).status_code, 200)

    def test_invalid_year_never_creates_jobs(self):
        self.client.force_login(self.manager)
        url = reverse("recurring_jobs")
        self.assertEqual(self.client.get(url, {"year": 20999}).status_code, 400)
        self.assertEqual(self.client.post(url, {"year": "invalid", "confirm": "yes"}).status_code, 400)
        self.assertFalse(Job.objects.exists())
