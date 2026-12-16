"""Regression coverage for restricted project financial estimates."""
from decimal import Decimal
from django.urls import reverse
from django.contrib.auth.models import Group
from accounts.models import EmployeeProfile, EmployeeFinancialProfile
from reports.services.project_profitability import project_profitability
from reports.tests.test_views import ReportViewTestBase
from timesheets.models import Customer, Job, Timesheet


class ProjectProfitabilityTests(ReportViewTestBase):
    def test_superuser_only(self):
        url = reverse("project_profitability_report")
        supervisors, _ = Group.objects.get_or_create(name="Supervisors")
        self.other_employee.groups.add(supervisors)
        self.management_user.groups.add(supervisors, *self.project_manager.groups.all())
        self.management_user.is_staff = True
        self.management_user.save(update_fields=["is_staff"])
        for user in (self.employee, self.other_employee, self.project_manager, self.management_user):
            self.client.force_login(user)
            response = self.client.get(url, {"run": "1"})
            self.assertNotEqual(response.status_code, 200)
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_estimates_include_free_text_and_exclude_drafts(self):
        employee_profile, _ = EmployeeProfile.objects.get_or_create(user=self.employee)
        profile, _ = EmployeeFinancialProfile.objects.get_or_create(employee=employee_profile)
        profile.annual_salary = Decimal("104000")
        profile.financial_configuration_complete = True
        customer = Customer.objects.create(name="Test customer", customer_billing_rate=Decimal("150"))
        Job.objects.create(job_number="26001", customer=customer)
        profile.save()
        approved = self.make_timesheet(status=Timesheet.Status.APPROVED)
        self.make_entry(approved, job_number="26001", regular="8")
        draft = self.make_timesheet(status=Timesheet.Status.DRAFT, week_start=self.week_start.replace(day=9))
        self.make_entry(draft, job_number="26001", regular="4")
        result = project_profitability(job_number="26001")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["total_hours"], Decimal("8"))
        self.assertEqual(row["estimated_revenue"], Decimal("1200"))
        self.assertEqual(row["labor_cost"], Decimal("419.36"))

    def test_invalid_productive_hours_are_reported_as_incomplete(self):
        employee_profile, _ = EmployeeProfile.objects.get_or_create(user=self.employee)
        profile, _ = EmployeeFinancialProfile.objects.get_or_create(employee=employee_profile)
        profile.annual_working_hours = Decimal("80")
        profile.financial_configuration_complete = True
        profile.save()
        approved = self.make_timesheet(status=Timesheet.Status.APPROVED)
        self.make_entry(approved, job_number="UNKNOWN", regular="8")
        row = project_profitability(job_number="UNKNOWN")["rows"][0]
        self.assertEqual(row["total_hours"], Decimal("8"))
        self.assertIsNone(row["labor_cost"])
        self.assertEqual(row["missing_cost_entries"], 1)

    def test_invalid_date_is_rejected(self):
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(reverse("project_profitability_report"), {"run":"1", "start":"not-a-date"}).status_code, 400)

    def test_incomplete_data_preserves_hours(self):
        approved = self.make_timesheet(status=Timesheet.Status.APPROVED)
        self.make_entry(approved, job_number="UNKNOWN", regular="8")
        row = project_profitability(job_number="UNKNOWN")["rows"][0]
        self.assertEqual(row["total_hours"], Decimal("8"))
        self.assertIsNone(row["labor_cost"])
        self.assertIsNone(row["estimated_revenue"])
        self.assertIsNone(row["estimated_profit"])
        self.assertIsNone(row["profit_margin"])

    def test_missing_cost_counts_distinct_employees_and_entries(self):
        approved = self.make_timesheet()
        self.make_entry(approved, job_number="UNKNOWN", regular="2")
        self.make_entry(approved, day_offset=1, job_number="UNKNOWN", regular="3")
        other = self.make_timesheet(employee=self.other_employee)
        self.make_entry(other, job_number="UNKNOWN", regular="4")
        row = project_profitability(job_number="UNKNOWN")["rows"][0]
        self.assertEqual(row["missing_employee_count"], 2)
        self.assertEqual(row["missing_cost_entries"], 3)
        self.assertEqual(row["missing_rate_entries"], 3)
        self.assertEqual(row["total_hours"], Decimal("9"))
        self.client.force_login(self.superuser)
        response = self.client.get(reverse("project_profitability_report"), {"run": "1", "job_number": "UNKNOWN"})
        self.assertContains(response, "Employee costs incomplete — 2 employees, 3 time entries")
        self.assertContains(response, "Customer billing rate unavailable — 3 time entries")
