"""Missing work codes are advisory while editing and mandatory at submission."""
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from timesheets.models import BulkImportJob, Expense, TimeEntry, Timesheet
from timesheets.services.submission import submit_timesheet
from timesheets.services.work_code_validation import missing_work_code_entries
from timesheets.tests.factories import write_timesheet_workbook
from timesheets.tests.test_timesheet_edit import TimesheetEditTestBase
from timesheets.views import _apply_bulk_import_status, _run_bulk_import_job


class WorkCodeValidationTests(TimesheetEditTestBase):
    def setUp(self):
        self.client.force_login(self.employee)
        self.timesheet = self.make_timesheet()
        self.submit_url = reverse("timesheet_submit", args=[self.timesheet.pk])
        self.edit_url = reverse("timesheet_edit", args=[self.timesheet.pk])
        self.detail_url = reverse("timesheet_detail", args=[self.timesheet.pk])

    def entry(self, row_order=1, **overrides):
        values = {"job_number": self.valid_job.job_number, "regular_hours": Decimal("2")}
        values.update(overrides)
        return TimeEntry.objects.create(
            timesheet=self.timesheet,
            work_date=values.pop("work_date", self.work_date),
            row_order=row_order,
            **values,
        )

    def test_regular_overtime_doubletime_and_linked_or_free_text_jobs(self):
        entries = [
            self.entry(1, job_number="AD-HOC", regular_hours=Decimal("0.25")),
            self.entry(2, regular_hours=0, overtime_hours=Decimal("1.5")),
            self.entry(3, job_number="", job=self.valid_job, regular_hours=0, doubletime_hours=1),
            self.entry(4, job_number="  ", job=self.valid_job),
        ]
        self.assertEqual(missing_work_code_entries(self.timesheet), entries)
        self.assertEqual(entries[3].job_display, self.valid_job.job_number)
        with self.assertRaisesRegex(ValueError, "4 time entries"):
            submit_timesheet(self.timesheet, self.employee)

    def test_zero_hours_internal_work_and_coded_jobs_are_allowed(self):
        self.entry(1, regular_hours=0)
        self.entry(2, job_number="", regular_hours=8)
        self.entry(3, job_number="  ", regular_hours=8)
        self.entry(4, work_code=self.work_code)
        # Expense-only and parts-only rows need no work code.
        expense_row = self.entry(5, regular_hours=0)
        Expense.objects.create(time_entry=expense_row, miles=10)
        self.assertEqual(missing_work_code_entries(self.timesheet), [])
        submitted = submit_timesheet(self.timesheet, self.employee)
        self.assertEqual(submitted.status, Timesheet.Status.SUBMITTED)

    @patch("timesheets.views.queue_email_job")
    def test_direct_post_blocked_then_corrected_submission_succeeds(self, queue_email):
        entry = self.entry()
        response = self.client.post(self.submit_url, follow=True)
        self.assertRedirects(response, self.detail_url)
        self.assertContains(response, "Work code required before submission")
        self.timesheet.refresh_from_db()
        self.assertEqual(self.timesheet.status, Timesheet.Status.DRAFT)
        self.assertIsNone(self.timesheet.submitted_at)
        self.assertIsNone(self.timesheet.submitted_by)
        queue_email.assert_not_called()
        entry.refresh_from_db()
        self.assertIsNone(entry.work_code_id)
        self.assertEqual(entry.regular_hours, Decimal("2"))

        # A normal autosave fixes the problem; a second submission may proceed.
        data = {"timesheet_id": self.timesheet.pk, "entries_per_day": "5"}
        data.update(self.row_post(job_number=self.valid_job.job_number, regular_hours="2", work_code=str(self.work_code.pk)))
        self.assertEqual(self.client.post(reverse("timesheet_autosave"), data).json(), {"ok": True})
        response = self.client.post(self.submit_url)
        self.assertRedirects(response, reverse("timesheet_submitted", args=[self.timesheet.pk]))
        self.timesheet.refresh_from_db()
        self.assertEqual(self.timesheet.status, Timesheet.Status.SUBMITTED)
        queue_email.assert_called_once()

        # A stale editor may not remove a code from a submitted sheet.
        data.update(self.row_post(job_number=self.valid_job.job_number, regular_hours="2", work_code=""))
        self.assertEqual(self.client.post(reverse("timesheet_autosave"), data).status_code, 403)
        self.assertEqual(self.timesheet.entries.get().work_code_id, self.work_code.pk)

    @patch("timesheets.views.queue_email_job")
    def test_rejected_and_reopened_resubmission_are_blocked(self, queue_email):
        self.entry()
        for status in (Timesheet.Status.REJECTED, Timesheet.Status.REOPENED):
            with self.subTest(status=status):
                Timesheet.objects.filter(pk=self.timesheet.pk).update(status=status)
                response = self.client.post(self.submit_url)
                self.assertRedirects(response, self.detail_url)
                self.timesheet.refresh_from_db()
                self.assertEqual(self.timesheet.status, status)
        queue_email.assert_not_called()

    def test_weekly_manual_save_and_autosave_accept_missing_code(self):
        data = {"timesheet_id": self.timesheet.pk, "entries_per_day": "5"}
        data.update(self.row_post(job_number=self.valid_job.job_number, regular_hours="4"))
        self.assertRedirects(self.client.post(self.edit_url, data), self.edit_url)
        self.assertEqual(self.timesheet.entries.get().regular_hours, Decimal("4"))
        data.update(self.row_post(job_number=self.valid_job.job_number, regular_hours="5"))
        response = self.client.post(reverse("timesheet_autosave"), data)
        self.assertEqual(response.json(), {"ok": True})
        self.assertEqual(self.timesheet.entries.get().regular_hours, Decimal("5"))
        self.assertIsNone(self.timesheet.entries.get().work_code_id)

    @patch("timesheets.views.timezone.localdate")
    def test_daily_save_and_autosave_accept_missing_code(self, localdate):
        localdate.return_value = self.work_date
        data = {"work_date": self.work_date.isoformat(), "entries_per_day": "5"}
        data.update(self.row_post(job_number=self.valid_job.job_number, overtime_hours="1"))
        self.assertRedirects(self.client.post(reverse("timesheet_today"), data), reverse("timesheet_today"))
        data.update(self.row_post(job_number=self.valid_job.job_number, overtime_hours="2"))
        response = self.client.post(reverse("timesheet_autosave"), data)
        self.assertEqual(response.json(), {"ok": True})
        self.assertEqual(self.timesheet.entries.get().overtime_hours, Decimal("2"))
        self.assertIsNone(self.timesheet.entries.get().work_code_id)

    @patch("timesheets.views.timezone.localdate")
    def test_both_editors_render_warning_and_not_html_required(self, localdate):
        localdate.return_value = self.work_date
        self.entry()
        for url in (self.edit_url, reverse("timesheet_today")):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'work-code-select-compact border-warning bg-warning-subtle text-warning-emphasis')
                self.assertContains(response, "Work code required before submission.")
                self.assertContains(response, "Drafts can still be saved.")
                self.assertContains(response, "js/work-code-validation.js")
                self.assertContains(response, 'aria-invalid="true"', count=1)
        # Correction removes the server-rendered highlight on both editors.
        self.timesheet.entries.update(work_code=self.work_code)
        for url in (self.edit_url, reverse("timesheet_today")):
            self.assertNotContains(self.client.get(url), 'aria-invalid="true"')

    def test_review_and_confirmation_list_all_problem_rows(self):
        self.entry()
        self.entry(2, work_date=self.work_date + timedelta(days=1))
        for url in (self.detail_url, self.submit_url):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, "Work codes required before submission.")
                self.assertContains(response, "Monday 07/27/2026, row 1")
                self.assertContains(response, "Tuesday 07/28/2026, row 2")
                self.assertContains(response, "disabled>Submit</button>")
        self.timesheet.entries.update(work_code=self.work_code)
        for url in (self.detail_url, self.submit_url):
            response = self.client.get(url)
            self.assertNotContains(response, "Work codes required before submission.")
            self.assertNotContains(response, "disabled>Submit</button>")

    def test_historical_approved_timesheet_is_not_changed_or_flagged(self):
        entry = self.entry()
        Timesheet.objects.filter(pk=self.timesheet.pk).update(status=Timesheet.Status.APPROVED)
        response = self.client.get(self.detail_url)
        self.assertNotContains(response, "Work codes required before submission.")
        entry.refresh_from_db()
        self.assertIsNone(entry.work_code_id)
        self.assertEqual(entry.regular_hours, Decimal("2"))
        self.timesheet.refresh_from_db()
        self.assertEqual(self.timesheet.status, Timesheet.Status.APPROVED)

    def test_bulk_web_import_keeps_missing_code_workbook_as_draft(self):
        for requested in ("mark_submitted", "mark_approved"):
            with self.subTest(requested=requested), TemporaryDirectory() as temp:
                root = Path(temp)
                workbook = write_timesheet_workbook(
                    root / "missing-code.xlsx",
                    week_start=self.week_start,
                    time_rows=[{
                        "row": 20, "date": self.week_start,
                        "job_number": self.valid_job.job_number,
                        "regular": 2, "work_code": "",
                    }],
                )
                stream = BytesIO()
                with ZipFile(stream, "w") as archive:
                    archive.write(workbook, "missing-code.xlsx")
                with override_settings(MEDIA_ROOT=root):
                    bulk = BulkImportJob.objects.create(
                        employee=self.employee,
                        uploaded_zip=SimpleUploadedFile("test.zip", stream.getvalue()),
                    )
                    _run_bulk_import_job(bulk.pk, **{requested: True})
                bulk.refresh_from_db()
                self.assertEqual(bulk.imported_files, 1)
                self.assertEqual(bulk.failed_files, 0)
                self.assertIn("Kept as Draft", bulk.results_json[0]["message"])
                self.timesheet.refresh_from_db()
                self.assertEqual(self.timesheet.status, Timesheet.Status.DRAFT)
                self.assertIsNone(self.timesheet.submitted_at)
                self.assertIsNone(self.timesheet.entries.get().work_code_id)
                self.assertEqual(self.timesheet.entries.get().regular_hours, Decimal("2"))

    def test_bulk_status_accepts_coded_job_hours(self):
        self.entry(work_code=self.work_code)
        updated = _apply_bulk_import_status(
            self.timesheet, self.employee, mark_submitted=True,
        )
        self.assertEqual(updated.status, Timesheet.Status.SUBMITTED)

    def test_trusted_historical_import_can_preserve_approved_status(self):
        self.entry()
        updated = _apply_bulk_import_status(
            self.timesheet, self.employee, mark_approved=True, historical_import=True,
        )
        self.assertEqual(updated.status, Timesheet.Status.APPROVED)
        self.assertIsNone(updated.entries.get().work_code_id)
