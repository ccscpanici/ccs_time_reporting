"""Regression coverage for read-only timesheet description prefixes."""

from django.urls import reverse
from django.utils import timezone

from timesheets.models import DescriptionPrefix, Timesheet
from .test_timesheet_workflows import TimesheetWorkflowBase


class DescriptionPrefixDisplayTests(TimesheetWorkflowBase):
    def setUp(self):
        self.prog = DescriptionPrefix.objects.create(code="Prog")
        self.panel = DescriptionPrefix.objects.create(code="[Panel Fab]", active=False)

    def make_description_entries(self, timesheet):
        cases = [
            (self.prog, "Developed PLC logic", "[Prog] Developed PLC logic"),
            (self.panel, "Wired control panel", "[Panel Fab] Wired control panel"),
            (None, "Attended project meeting", "Attended project meeting"),
            (self.prog, "[Prog] Existing prefix", "[Prog] Existing prefix"),
            (self.prog, "Checked A & B < 5", "[Prog] Checked A &amp; B &lt; 5"),
            (self.prog, "", "[Prog]"),
        ]
        result = []
        for i, (prefix, description, expected) in enumerate(cases):
            entry = self.add_entry(
                timesheet,
                work_date=timesheet.week_dates[i // 5],
                row_order=i % 5 + 1,
                regular="1.00",
                description_prefix=prefix,
                description=description,
            )
            result.append((entry, description, expected))
        return result

    def assert_description_cells(self, response, entries):
        for entry, description, expected in entries:
            with self.subTest(description=description):
                self.assertContains(response, f"<td>{expected}</td>", html=True)
                entry.refresh_from_db()
                self.assertEqual(entry.description, description)
        self.assertNotContains(response, "[Prog] [Prog]")
        self.assertNotContains(response, "[[Panel Fab]]")

    def test_owner_read_only_detail_renders_combined_description(self):
        timesheet = self.make_timesheet()
        entries = self.make_description_entries(timesheet)
        self.client.force_login(self.employee)
        response = self.client.get(reverse("timesheet_detail", args=[timesheet.pk]))
        self.assertTemplateUsed(response, "timesheets/detail.html")
        self.assert_description_cells(response, entries)

    def test_supervisor_read_only_review_renders_combined_description(self):
        timesheet = self.make_timesheet(
            status=Timesheet.Status.APPROVED, submitted_at=timezone.now()
        )
        entries = self.make_description_entries(timesheet)
        self.client.force_login(self.manager)
        response = self.client.get(reverse("timesheet_supervisor_review", args=[timesheet.pk]))
        self.assertTemplateUsed(response, "timesheets/supervisor_review.html")
        self.assert_description_cells(response, entries)

    def test_edit_form_keeps_description_and_prefix_separate(self):
        timesheet = self.make_timesheet()
        entry = self.add_entry(
            timesheet, description_prefix=self.prog, description="Developed PLC logic"
        )
        self.client.force_login(self.employee)
        response = self.client.get(reverse("timesheet_edit", args=[timesheet.pk]))
        self.assertContains(response, 'value="Developed PLC logic"')
        self.assertContains(response, f'<option value="{self.prog.pk}" selected>Prog</option>', html=True)
        self.assertNotContains(response, 'value="[Prog] Developed PLC logic"')
        entry.refresh_from_db()
        self.assertEqual(entry.description, "Developed PLC logic")
