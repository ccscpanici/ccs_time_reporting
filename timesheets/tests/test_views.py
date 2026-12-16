"""Regression tests for timesheets/views."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone
from .base import AppTestCase

from accounts.models import EmployeeProfile
from timesheets.models import EmailJob, TimeEntry, Timesheet, TimesheetReopenRequest, WorkCode


User = get_user_model()


class TimesheetViewTestBase(AppTestCase):
    """Exercise the timesheet view test base workflow and protect its expected behavior from regressions."""
    week_start = date(2026, 7, 26)

    @classmethod
    def setUpTestData(cls):
        """Provide the set up test data helper used by this test suite."""
        cls.employee = User.objects.create_user(
            username="employee",
            password="test-password",
            first_name="Test",
            last_name="Employee",
            email="employee@gotoccs.com",
        )
        cls.other_employee = User.objects.create_user(
            username="other",
            password="test-password",
            first_name="Other",
            last_name="Employee",
            email="other@gotoccs.com",
        )
        cls.project_manager = User.objects.create_user(
            username="manager",
            password="test-password",
            first_name="Project",
            last_name="Manager",
            email="manager@gotoccs.com",
        )
        cls.management_user = User.objects.create_user(
            username="management",
            password="test-password",
            first_name="Management",
            last_name="User",
            email="management@gotoccs.com",
        )

        project_managers, _ = Group.objects.get_or_create(
            name="Supervisors"
        )
        
        management_staff, _ = Group.objects.get_or_create(
            name="Management Staff"
        )

        cls.project_manager.groups.add(project_managers)
        cls.management_user.groups.add(management_staff)

        EmployeeProfile.objects.create(
            user=cls.employee,
            supervisor=cls.project_manager,
        )
        EmployeeProfile.objects.create(user=cls.other_employee)
        EmployeeProfile.objects.create(user=cls.project_manager)
        EmployeeProfile.objects.create(user=cls.management_user)

    def make_timesheet(self, employee=None, status=Timesheet.Status.DRAFT, with_entry=False, week_start=None):
        """Provide the make timesheet helper used by this test suite."""
        timesheet = Timesheet.objects.create(
            employee=employee or self.employee,
            week_start=week_start or self.week_start,
            status=status,
            submitted_at=timezone.now() if status != Timesheet.Status.DRAFT else None,
        )
        if with_entry:
            TimeEntry.objects.create(
                timesheet=timesheet,
                work_date=timesheet.week_start,
                row_order=1,
                job_number="26001",
                regular_hours=8,
                description="Test work",
            )
        return timesheet


class AuthenticationAndOwnershipTests(TimesheetViewTestBase):
    """Exercise the authentication and ownership workflow and protect its expected behavior from regressions."""
    def test_anonymous_user_is_redirected_to_login(self):
        """Verify that anonymous user is redirected to login."""
        response = self.client.get(reverse("timesheet_list"))
        self.assertRedirects(response, f"{reverse('login')}?next={reverse('timesheet_list')}")

    def test_employee_can_view_own_timesheet(self):
        """Verify that employee can view own timesheet."""
        timesheet = self.make_timesheet()
        self.client.force_login(self.employee)

        response = self.client.get(reverse("timesheet_detail", args=[timesheet.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["timesheet"], timesheet)

    def test_employee_cannot_view_another_employees_timesheet(self):
        """Verify that employee cannot view another employees timesheet."""
        timesheet = self.make_timesheet(employee=self.other_employee)
        self.client.force_login(self.employee)

        response = self.client.get(reverse("timesheet_detail", args=[timesheet.pk]))

        self.assertEqual(response.status_code, 404)

    def test_assigned_project_manager_can_view_employee_timesheet(self):
        """Verify that assigned supervisor can view submitted employee timesheet."""
        timesheet = self.make_timesheet(status=Timesheet.Status.SUBMITTED)
        self.client.force_login(self.project_manager)

        response = self.client.get(reverse("timesheet_detail", args=[timesheet.pk]))

        self.assertEqual(response.status_code, 200)

    def test_management_staff_can_view_any_timesheet(self):
        """Verify that management staff can view any timesheet."""
        timesheet = self.make_timesheet(employee=self.other_employee)
        self.client.force_login(self.management_user)

        response = self.client.get(reverse("timesheet_detail", args=[timesheet.pk]))

        self.assertEqual(response.status_code, 200)


class TimesheetCreateTests(TimesheetViewTestBase):
    """Exercise the timesheet create workflow and protect its expected behavior from regressions."""
    def test_create_timesheet_requires_sunday(self):
        """Verify that create timesheet requires sunday."""
        self.client.force_login(self.employee)

        response = self.client.post(
            reverse("timesheet_create"),
            {"week_start": "2026-07-27", "entries_per_day": 5},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please choose a Sunday")
        self.assertFalse(Timesheet.objects.filter(employee=self.employee).exists())

    def test_create_timesheet_creates_draft_and_redirects_to_edit(self):
        """Verify that create timesheet creates draft and redirects to edit."""
        self.client.force_login(self.employee)

        response = self.client.post(
            reverse("timesheet_create"),
            {"week_start": self.week_start.isoformat(), "entries_per_day": 7},
        )

        timesheet = Timesheet.objects.get(employee=self.employee, week_start=self.week_start)
        self.assertEqual(timesheet.status, Timesheet.Status.DRAFT)
        self.assertEqual(timesheet.entries_per_day, 7)
        self.assertRedirects(response, reverse("timesheet_edit", args=[timesheet.pk]))

    def test_create_existing_week_opens_existing_timesheet(self):
        """Verify that create existing week opens existing timesheet."""
        timesheet = self.make_timesheet()
        self.client.force_login(self.employee)

        response = self.client.post(
            reverse("timesheet_create"),
            {"week_start": self.week_start.isoformat(), "entries_per_day": 10},
        )

        self.assertEqual(Timesheet.objects.filter(employee=self.employee, week_start=self.week_start).count(), 1)
        self.assertRedirects(response, reverse("timesheet_edit", args=[timesheet.pk]))


class TimesheetSubmissionTests(TimesheetViewTestBase):
    """Exercise the timesheet submission workflow and protect its expected behavior from regressions."""
    @patch("timesheets.views.queue_email_job")
    def test_owner_can_submit_nonempty_draft(self, send_email):
        """Verify that owner can submit nonempty draft."""
        timesheet = self.make_timesheet(with_entry=True)
        code, _ = WorkCode.objects.get_or_create(code="1800", defaults={"description": "Test code"})
        timesheet.entries.update(work_code=code)
        self.client.force_login(self.employee)

        response = self.client.post(reverse("timesheet_submit", args=[timesheet.pk]))

        timesheet.refresh_from_db()
        self.assertEqual(timesheet.status, Timesheet.Status.SUBMITTED)
        self.assertEqual(timesheet.submitted_by, self.employee)
        self.assertIsNotNone(timesheet.submitted_at)
        send_email.assert_called_once()
        self.assertRedirects(response, reverse("timesheet_submitted", args=[timesheet.pk]))

    @patch("timesheets.views.queue_email_job")
    def test_empty_timesheet_remains_draft(self, send_email):
        """Verify that empty timesheet remains draft."""
        timesheet = self.make_timesheet()
        self.client.force_login(self.employee)

        response = self.client.post(reverse("timesheet_submit", args=[timesheet.pk]))

        timesheet.refresh_from_db()
        self.assertEqual(timesheet.status, Timesheet.Status.DRAFT)
        send_email.assert_not_called()
        self.assertRedirects(response, reverse("timesheet_detail", args=[timesheet.pk]))

    def test_user_cannot_submit_another_employees_timesheet(self):
        """Verify that user cannot submit another employees timesheet."""
        timesheet = self.make_timesheet(employee=self.other_employee, with_entry=True)
        self.client.force_login(self.employee)

        response = self.client.post(reverse("timesheet_submit", args=[timesheet.pk]))

        self.assertEqual(response.status_code, 404)
        timesheet.refresh_from_db()
        self.assertEqual(timesheet.status, Timesheet.Status.DRAFT)


class TimesheetApprovalTests(TimesheetViewTestBase):
    """Exercise the timesheet approval workflow and protect its expected behavior from regressions."""
    def test_project_manager_approval_list_only_contains_direct_reports(self):
        """Verify that project manager approval list only contains direct reports."""
        direct_report_sheet = self.make_timesheet(status=Timesheet.Status.SUBMITTED)
        unrelated_sheet = self.make_timesheet(
            employee=self.other_employee,
            status=Timesheet.Status.SUBMITTED,
        )
        self.client.force_login(self.project_manager)

        response = self.client.get(reverse("timesheet_approvals"))

        self.assertEqual(response.status_code, 200)
        self.assertIn(direct_report_sheet, response.context["timesheets"])
        self.assertNotIn(unrelated_sheet, response.context["timesheets"])

    @patch("timesheets.views.queue_email_job")
    def test_assigned_project_manager_can_approve_submitted_timesheet(self, queue_email):
        """Verify that assigned project manager can approve submitted timesheet."""
        timesheet = self.make_timesheet(status=Timesheet.Status.SUBMITTED)
        self.client.force_login(self.project_manager)

        response = self.client.post(reverse("timesheet_approve", args=[timesheet.pk]))

        timesheet.refresh_from_db()
        self.assertEqual(timesheet.status, Timesheet.Status.APPROVED)
        self.assertEqual(timesheet.approved_by, self.project_manager)
        self.assertEqual(queue_email.call_count, 2)
        self.assertRedirects(response, reverse("timesheet_approvals"))

    def test_unassigned_project_manager_cannot_approve_timesheet(self):
        """Verify that unassigned project manager cannot approve timesheet."""
        timesheet = self.make_timesheet(
            employee=self.other_employee,
            status=Timesheet.Status.SUBMITTED,
        )
        self.client.force_login(self.project_manager)

        response = self.client.post(
            reverse("timesheet_approve", args=[timesheet.pk])
        )

        timesheet.refresh_from_db()

        self.assertEqual(response.status_code, 404)
        self.assertEqual(timesheet.status, Timesheet.Status.SUBMITTED)

    @patch("timesheets.views.queue_email_job")
    def test_assigned_project_manager_can_reject_with_reason(self, send_email):
        """Verify that assigned project manager can reject with reason."""
        timesheet = self.make_timesheet(status=Timesheet.Status.SUBMITTED)
        self.client.force_login(self.project_manager)

        response = self.client.post(
            reverse("timesheet_reject", args=[timesheet.pk]),
            {"reason": "Please correct the job number."},
        )

        timesheet.refresh_from_db()
        self.assertEqual(timesheet.status, Timesheet.Status.REJECTED)
        self.assertEqual(timesheet.rejected_by, self.project_manager)
        self.assertEqual(timesheet.rejection_reason, "Please correct the job number.")
        send_email.assert_called_once()
        self.assertRedirects(response, reverse("timesheet_approvals"))

    def test_management_staff_can_mark_exported_timesheet_invoiced(self):
        """Verify that management staff can mark exported timesheet invoiced."""
        timesheet = self.make_timesheet(status=Timesheet.Status.EXPORTED_TO_QUICKBOOKS)
        self.client.force_login(self.management_user)

        response = self.client.post(reverse("timesheet_mark_invoiced", args=[timesheet.pk]))

        timesheet.refresh_from_db()
        self.assertEqual(timesheet.status, Timesheet.Status.INVOICED)
        self.assertEqual(timesheet.invoiced_by, self.management_user)
        self.assertRedirects(response, reverse("timesheet_detail", args=[timesheet.pk]))


class ReopenRequestTests(TimesheetViewTestBase):
    """Exercise the reopen request workflow and protect its expected behavior from regressions."""
    def test_employee_request_is_pending_when_supervisor_is_assigned(self):
        """Verify that employee request is pending when supervisor is assigned."""
        timesheet = self.make_timesheet(status=Timesheet.Status.APPROVED)
        self.client.force_login(self.employee)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("timesheet_reopen_request", args=[timesheet.pk]),
                {"reason": "I need to correct Thursday.", "priority": "medium"},
            )

        reopen_request = TimesheetReopenRequest.objects.get(timesheet=timesheet)
        self.assertEqual(reopen_request.status, "pending")
        self.assertEqual(reopen_request.supervisor, self.project_manager)
        self.assertEqual(reopen_request.requested_by, self.employee)

        job = EmailJob.objects.get(
            job_type=EmailJob.JobType.TIMESHEET_REOPEN_REQUEST,
            timesheet=timesheet,
        )
        self.assertEqual(job.actor, self.employee)
        self.assertEqual(job.status, EmailJob.Status.PENDING)
        self.assertEqual(job.payload["reopen_request_id"], reopen_request.pk)

        self.assertRedirects(response, reverse("timesheet_detail", args=[timesheet.pk]))

    def test_request_without_supervisor_is_automatically_approved(self):
        """Verify that request without supervisor is automatically approved."""
        timesheet = self.make_timesheet(employee=self.other_employee, status=Timesheet.Status.APPROVED)
        self.client.force_login(self.other_employee)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("timesheet_reopen_request", args=[timesheet.pk]),
                {"reason": "Correction needed.", "priority": "low"},
            )

        reopen_request = TimesheetReopenRequest.objects.get(timesheet=timesheet)
        timesheet.refresh_from_db()
        self.assertEqual(reopen_request.status, "approved")
        self.assertEqual(timesheet.status, Timesheet.Status.REOPENED)

        employee_job = EmailJob.objects.get(
            job_type=EmailJob.JobType.TIMESHEET_REOPEN_APPROVED_EMPLOYEE,
            timesheet=timesheet,
        )
        self.assertEqual(employee_job.actor, self.other_employee)
        self.assertEqual(employee_job.status, EmailJob.Status.PENDING)
        self.assertEqual(
            employee_job.payload["reopen_request_id"],
            reopen_request.pk,
        )

        admin_job = EmailJob.objects.get(
            job_type=EmailJob.JobType.TIMESHEET_REOPENED_ADMIN,
            timesheet=timesheet,
        )
        self.assertEqual(admin_job.actor, self.other_employee)
        self.assertEqual(admin_job.status, EmailJob.Status.PENDING)

        self.assertRedirects(response, reverse("timesheet_detail", args=[timesheet.pk]))

    def test_management_staff_can_open_reopen_request_list(self):
        """Verify that management staff can open reopen request list."""
        self.client.force_login(self.management_user)

        response = self.client.get(reverse("reopen_request_list"))

        self.assertEqual(response.status_code, 200)

    def test_management_staff_can_approve_reopen_request(self):
        """Verify that management staff can approve reopen request."""
        timesheet = self.make_timesheet(status=Timesheet.Status.APPROVED)
        reopen_request = TimesheetReopenRequest.objects.create(
            timesheet=timesheet,
            requested_by=self.employee,
            supervisor=self.project_manager,
            reason="Correction needed.",
        )
        self.client.force_login(self.management_user)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("reopen_request_approve", args=[reopen_request.pk]),
                {"decision_notes": "Approved."},
            )

        reopen_request.refresh_from_db()
        timesheet.refresh_from_db()
        self.assertEqual(reopen_request.status, "approved")
        self.assertEqual(reopen_request.decided_by, self.management_user)

        employee_job = EmailJob.objects.get(
            job_type=EmailJob.JobType.TIMESHEET_REOPEN_APPROVED_EMPLOYEE,
            timesheet=timesheet,
        )
        self.assertEqual(employee_job.actor, self.management_user)
        self.assertEqual(employee_job.status, EmailJob.Status.PENDING)
        self.assertEqual(
            employee_job.payload["reopen_request_id"],
            reopen_request.pk,
        )

        admin_job = EmailJob.objects.get(
            job_type=EmailJob.JobType.TIMESHEET_REOPENED_ADMIN,
            timesheet=timesheet,
        )
        self.assertEqual(admin_job.actor, self.management_user)
        self.assertEqual(admin_job.status, EmailJob.Status.PENDING)
        self.assertEqual(timesheet.status, Timesheet.Status.REOPENED)
        self.assertRedirects(response, reverse("reopen_request_list"))
