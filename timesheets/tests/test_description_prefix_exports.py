"""Regression tests for PDF and Excel export formatting."""

from openpyxl import load_workbook
from pypdf import PdfReader

from timesheets.models import DescriptionPrefix
from timesheets.services.exporter import build_timesheet_excel, build_timesheet_pdf
from timesheets.services.workbook_mapping import DESCRIPTION_COL, TIME_ENTRY_CHUNKS, TIME_SHEET_NAME

from .test_exports import TimesheetExportTestBase


class DescriptionPrefixExportTests(TimesheetExportTestBase):
    def make_description_entries(self, timesheet):
        prog = DescriptionPrefix.objects.create(code="Prog")
        panel = DescriptionPrefix.objects.create(code="[Panel Fab]", active=False)
        cases = [
            (prog, "Updated PLC logic", "[Prog] Updated PLC logic"),
            (panel, "Wired control cabinet", "[Panel Fab] Wired control cabinet"),
            (None, "Unprefixed work", "Unprefixed work"),
            (prog, "[Prog] Existing prefix", "[Prog] Existing prefix"),
            (prog, "", "[Prog]"),
            (prog, "Checked A & B < 5", "[Prog] Checked A & B < 5"),
            (None, "[Other] Existing imported text", "[Other] Existing imported text"),
        ]
        entries = []
        for index, (prefix, description, expected) in enumerate(cases):
            entry = self.make_entry(
                timesheet,
                day_offset=index // 5,
                row_order=index % 5 + 1,
                description_prefix=prefix,
                description=description,
            )
            entries.append((entry, description, expected))
        return entries

    def test_excel_description_prefix_format(self):
        timesheet = self.make_timesheet()
        entries = self.make_description_entries(timesheet)
        workbook = load_workbook(build_timesheet_excel(timesheet))
        try:
            worksheet = workbook[TIME_SHEET_NAME]
            for index, (entry, description, expected) in enumerate(entries):
                row = TIME_ENTRY_CHUNKS[index // 5][0] + index % 5
                with self.subTest(description=description):
                    self.assertEqual(worksheet[f"{DESCRIPTION_COL}{row}"].value, expected)
                    entry.refresh_from_db()
                    self.assertEqual(entry.description, description)
        finally:
            workbook.close()

    def test_pdf_description_prefix_format(self):
        timesheet = self.make_timesheet()
        entries = self.make_description_entries(timesheet)
        reader = PdfReader(str(build_timesheet_pdf(timesheet)))
        pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        for entry, description, expected in entries:
            with self.subTest(description=description):
                self.assertIn(expected, pdf_text)
                entry.refresh_from_db()
                self.assertEqual(entry.description, description)
        self.assertNotIn("[Prog] [Prog]", pdf_text)
        self.assertNotIn("[[Panel Fab]]", pdf_text)

    def test_pdf_uses_short_bonus_heading_in_both_tables(self):
        timesheet = self.make_timesheet()
        self.make_entry(timesheet)
        reader = PdfReader(str(build_timesheet_pdf(timesheet)))
        pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        timesheet_text, expense_text = pdf_text.split("Expense Report", 1)

        self.assertGreaterEqual(timesheet_text.count("SU Bonus"), 7)
        self.assertGreaterEqual(expense_text.count("SU Bonus"), 7)
        self.assertIn("Startup Bonus Rate:", timesheet_text)
        self.assertIn("Startup Bonus Summary", timesheet_text)
        self.assertIn("Startup Bonus Total:", timesheet_text)
