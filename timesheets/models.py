"""Application support code for models."""

from datetime import timedelta
from decimal import Decimal
import re
from django.conf import settings
from django.db import models
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError
from django.urls import reverse
from djmoney.models.fields import MoneyField
from djmoney.money import Money
from django.utils import timezone


class Customer(models.Model):
    """Provide customer behavior for this module."""
    name = models.CharField(max_length=255, unique=True)
    active = models.BooleanField(default=True)
    customer_billing_rate = models.DecimalField(max_digits=9, decimal_places=2, default=140, db_default=140)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(customer_billing_rate__gte=0), name="ts_customer_billing_gte0")]

    def __str__(self):
        """Provide the str operation for this module."""
        return self.name




def infer_job_year_and_month(job_number):
    """Infer CCS job year/month from a job number.

    Numeric jobs use the first two digits as the year, e.g. 26021 -> 2026.
    Support-style jobs like SCL2603 use the first four digits after the prefix,
    where 26 is the year and 03 is the month.
    """
    raw = (job_number or "").strip().upper()
    if not raw:
        return None, None

    support_match = re.match(r"^[A-Z]+(\d{2})(\d{2})(?:\D|$)", raw)
    if support_match:
        yy = int(support_match.group(1))
        month = int(support_match.group(2))
        if 1 <= month <= 12:
            return 2000 + yy, month
        return 2000 + yy, None

    numeric_match = re.match(r"^(\d{2})", raw)
    if numeric_match:
        return 2000 + int(numeric_match.group(1)), None

    return None, None

class Job(models.Model):
    """Provide job behavior for this module."""
    STATUS_ACTIVE = "Job Active"
    STATUS_QUOTING = "Quoting in Progress"
    STATUS_QUOTING_LEGACY = "Quoting In Progress"
    STATUS_QUOTE_SUBMITTED = "Quote Submitted"
    STATUS_COMPLETE = "Job Complete"
    STATUS_LOST = "Project Lost"
    STATUS_INVOICED = "Invoiced"
    STATUS_UNKNOWN = "Unknown Status"

    JOB_STATUS_CHOICES = [
        (STATUS_ACTIVE, STATUS_ACTIVE),
        (STATUS_QUOTING, STATUS_QUOTING),
        (STATUS_QUOTE_SUBMITTED, STATUS_QUOTE_SUBMITTED),
        (STATUS_COMPLETE, STATUS_COMPLETE),
        (STATUS_LOST, STATUS_LOST),
        (STATUS_INVOICED, STATUS_INVOICED),
        (STATUS_UNKNOWN, STATUS_UNKNOWN),
    ]

    INVOICE_STATUS_FINAL = "Final"
    INVOICE_STATUS_INVOICED = "Invoiced"
    INVOICE_STATUS_NONE = "None"
    INVOICE_STATUS_NONE_PER_ML = "None per ML"
    INVOICE_STATUS_PROGRESS = "Progress"

    INVOICE_STATUS_CHOICES = [
        ("", "---------"),
        (INVOICE_STATUS_FINAL, INVOICE_STATUS_FINAL),
        (INVOICE_STATUS_INVOICED, INVOICE_STATUS_INVOICED),
        (INVOICE_STATUS_NONE, INVOICE_STATUS_NONE),
        (INVOICE_STATUS_NONE_PER_ML, INVOICE_STATUS_NONE_PER_ML),
        (INVOICE_STATUS_PROGRESS, INVOICE_STATUS_PROGRESS),
    ]

    WARNING_STATUSES = {
        STATUS_QUOTING,
        STATUS_QUOTING_LEGACY,
        STATUS_QUOTE_SUBMITTED,
        STATUS_COMPLETE,
        STATUS_LOST,
        STATUS_INVOICED,
        STATUS_UNKNOWN,
    }

    job_number = models.CharField(max_length=50, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="jobs", null=True, blank=True)
    description = models.CharField(max_length=255, blank=True)
    active = models.BooleanField(default=True)

    year = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    job_month = models.PositiveSmallIntegerField(null=True, blank=True)
    job_type = models.CharField(max_length=100, blank=True)
    cfr_job_number = models.CharField(max_length=100, blank=True)
    job_status = models.CharField(max_length=100, choices=JOB_STATUS_CHOICES, default=STATUS_UNKNOWN, blank=True)
    invoice_status = models.CharField(max_length=100, choices=INVOICE_STATUS_CHOICES, blank=True)
    work_type = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=255, blank=True)
    customer_contact = models.CharField(max_length=255, blank=True)
    customer_po = models.CharField(max_length=100, blank=True)
    lead = models.CharField(max_length=255, blank=True)
    lead_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="led_jobs",
    )
    quote_date = models.DateField(null=True, blank=True)
    accepted_date = models.DateField(null=True, blank=True)
    quote_number = models.CharField(max_length=100, blank=True)
    comments = models.TextField(blank=True)
    engineer_01 = models.CharField(max_length=255, blank=True)
    engineer_01_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_01_jobs",
    )
    engineer_02 = models.CharField(max_length=255, blank=True)
    engineer_02_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_02_jobs",
    )
    engineer_03 = models.CharField(max_length=255, blank=True)
    engineer_03_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_03_jobs",
    )
    engineer_04 = models.CharField(max_length=255, blank=True)
    engineer_04_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_04_jobs",
    )
    engineer_05 = models.CharField(max_length=255, blank=True)
    engineer_05_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_05_jobs",
    )
    engineer_06 = models.CharField(max_length=255, blank=True)
    engineer_06_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_06_jobs",
    )
    engineer_07 = models.CharField(max_length=255, blank=True)
    engineer_07_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_07_jobs",
    )
    engineer_08 = models.CharField(max_length=255, blank=True)
    engineer_08_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_08_jobs",
    )
    engineer_09 = models.CharField(max_length=255, blank=True)
    engineer_09_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_09_jobs",
    )
    engineer_10 = models.CharField(max_length=255, blank=True)
    engineer_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="engineering_jobs",
    )
    engineer_10_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="engineer_10_jobs",
    )
    import_source = models.CharField(max_length=255, blank=True)
    last_imported_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["-year", "job_number"]

    def save(self, *args, **kwargs):
        """Provide the save operation for this module."""
        if not (self.job_status or "").strip():
            self.job_status = self.STATUS_UNKNOWN
        inferred_year, inferred_month = infer_job_year_and_month(self.job_number)
        if self.year is None:
            self.year = inferred_year
        if self.job_month is None:
            self.job_month = inferred_month
        super().save(*args, **kwargs)

    @property
    def requires_time_entry_warning(self):
        """Provide the requires time entry warning operation for this module."""
        return (self.job_status or self.STATUS_UNKNOWN) in self.WARNING_STATUSES

    @property
    def search_display(self):
        """Provide the search display operation for this module."""
        return f"{self.job_number} - {self.description}" if self.description else self.job_number

    def __str__(self):
        """Provide the str operation for this module."""
        return self.search_display


class RecurringJobSeries(models.Model):
    """Administrator configuration for one monthly support-job series."""

    prefix = models.CharField(
        max_length=12, unique=True,
        validators=[RegexValidator(r"^[A-Z]{1,12}\Z", "Use uppercase letters only.")],
        help_text="Customer prefix, e.g. SCL. Jobs are generated as PREFIXYYMM.",
    )
    customer = models.ForeignKey(
        Customer, on_delete=models.PROTECT, related_name="recurring_job_series",
    )
    description = models.CharField(
        max_length=255,
        help_text="Job description; optional tokens: {month}, {year}, {mm}.",
    )
    job_type = models.CharField(max_length=100, blank=True)
    work_type = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=255, blank=True)
    enabled = models.BooleanField(default=False, help_text="Only enabled series generate jobs.")

    auto_generate = models.BooleanField(default=False, db_default=False)
    auto_generate_date = models.DateField(null=True, blank=True, help_text="Next month to generate; must be the first of the month.")
    last_auto_generation = models.DateTimeField(null=True, blank=True, editable=False)
    last_generation_attempt = models.DateTimeField(null=True, blank=True, editable=False)
    last_generation_status = models.CharField(max_length=20, default="never", db_default="never", editable=False, choices=[("never", "Never Run"), ("success", "Success"), ("failed", "Failed")])
    last_generation_message = models.TextField(blank=True, default="", db_default="", editable=False)

    class Meta:
        ordering = ["prefix"]
        verbose_name_plural = "Recurring job series"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(prefix__regex=r"^[A-Z]{1,12}$"),
                name="ts_recurring_job_uppercase_prefix",
            ),
        ]

    def clean(self):
        super().clean()
        due = self.auto_generate_date
        if self.auto_generate and not due:
            raise ValidationError({"auto_generate_date": "Select the first month to generate."})
        if due and (due.day != 1 or not 2000 <= due.year <= 2099):
            raise ValidationError({"auto_generate_date": "Choose the first of a month from 2000 to 2099."})

    def clean_fields(self, exclude=None):
        self.prefix = (self.prefix or "").strip().upper()
        super().clean_fields(exclude=exclude)

    def save(self, *args, **kwargs):
        self.prefix = (self.prefix or "").strip().upper()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.prefix} — {self.customer}"


class JobListImport(models.Model):
    """Provide job list import behavior for this module."""
    STATUS_PREVIEWED = "previewed"
    STATUS_APPLIED = "applied"
    STATUS_FAILED = "failed"

    STATUS_CHOICES = [
        (STATUS_PREVIEWED, "Previewed"),
        (STATUS_APPLIED, "Applied"),
        (STATUS_FAILED, "Failed"),
    ]

    uploaded_file = models.FileField(upload_to="job_imports/%Y/%m/")
    original_filename = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PREVIEWED)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    added_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    unchanged_count = models.PositiveIntegerField(default=0)
    ignored_blank_count = models.PositiveIntegerField(default=0)
    ignored_year_row_count = models.PositiveIntegerField(default=0)
    ignored_invalid_count = models.PositiveIntegerField(default=0)
    unknown_leads = models.TextField(blank=True)
    unknown_engineers = models.TextField(blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["-created_at"]

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.original_filename or self.uploaded_file.name} - {self.status}"

    def record_result(self, result):
        """Provide the record result operation for this module."""
        self.added_count = result.added
        self.updated_count = result.updated
        self.unchanged_count = result.unchanged
        self.ignored_blank_count = result.ignored_blank
        self.ignored_year_row_count = result.ignored_year_rows
        self.ignored_invalid_count = result.ignored_invalid
        self.unknown_leads = "\n".join(sorted(result.unknown_leads))
        self.unknown_engineers = "\n".join(sorted(result.unknown_engineers))
        self.error_message = "\n".join(result.errors)


class ActiveProject(models.Model):
    """Provide active project behavior for this module."""
    job_number = models.CharField(max_length=50)
    budgeted_hours = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="active_projects_created",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="active_projects_updated",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["job_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["job_number"],
                name="unique_active_project_job_number",
            ),
        ]

    def __str__(self):
        """Provide the str operation for this module."""
        return self.job_number


class WorkCode(models.Model):
    """Provide work code behavior for this module."""
    code = models.CharField(max_length=20, unique=True)
    description = models.CharField(max_length=255)
    allows_overtime = models.BooleanField(default=True)
    active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["display_order", "code"]

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.code} - {self.description}"


class DescriptionPrefix(models.Model):
    """Optional, administrator-managed prefix for time-entry descriptions."""
    code = models.CharField(max_length=50, unique=True)
    active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["display_order", "code"]

    def __str__(self):
        return self.code


class MileageRate(models.Model):
    """Provide mileage rate behavior for this module."""
    year = models.PositiveIntegerField(unique=True)
    rate = models.DecimalField(max_digits=6, decimal_places=3)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["-year"]

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.year}: {self.rate}"

    @classmethod
    def rate_for_date(cls, work_date):
        """Provide the rate for date operation for this module."""
        exact = cls.objects.filter(year=work_date.year).first()
        if exact:
            return exact.rate
        latest = cls.objects.order_by("-year").first()
        if latest:
            return latest.rate
        return Decimal("0.720")


class OvernightRate(models.Model):
    """Provide overnight rate behavior for this module."""
    year = models.PositiveIntegerField(unique=True)
    rate = models.DecimalField(max_digits=8, decimal_places=2)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["-year"]

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.year}: ${self.rate:.2f}"

    @classmethod
    def rate_for_date(cls, work_date):
        """Provide the rate for date operation for this module."""
        exact = cls.objects.filter(year=work_date.year).first()
        if exact:
            return exact.rate
        latest = cls.objects.order_by("-year").first()
        if latest:
            return latest.rate
        return Decimal("50.00")


class Timesheet(models.Model):
    """Provide timesheet behavior for this module."""
    class Status(models.TextChoices):
        """Provide status behavior for this module."""
        DRAFT = "draft", "Draft"
        SUBMITTED = "submitted", "Submitted"
        REOPENED = "reopened", "Reopened"
        APPROVED = "approved", "Approved"
        EXPORTED_TO_QUICKBOOKS = "exported_to_quickbooks", "Exported to QuickBooks"
        INVOICED = "invoiced", "Invoiced"
        REJECTED = "rejected", "Rejected"
        VOID = "void", "Voided"

    class ExportFormat(models.TextChoices):
        """Provide export format behavior for this module."""
        EXCEL = "excel", "Excel Workbook"
        PDF = "pdf", "PDF Report"

    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="timesheets")
    week_start = models.DateField()
    entries_per_day = models.PositiveSmallIntegerField(default=5)
    template_entries_per_day = models.PositiveSmallIntegerField(default=5)
    # Snapshot of the yearly mileage reimbursement rate used for this timesheet.
    # Populated from MileageRate based on week_start when the timesheet is created.
    mileage_rate = models.DecimalField(max_digits=6, decimal_places=3, default=Decimal("0.720"))
    # Snapshot of the yearly overnight reimbursement rate used for this timesheet.
    overnight_rate = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("50.00"))

    status = models.CharField(max_length=30, choices=Status.choices, default=Status.DRAFT)
    submitted_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="submitted_timesheets",
    )
    submission_export_format = models.CharField(
        max_length=20,
        choices=ExportFormat.choices,
        blank=True,
    )

    reopened_at = models.DateTimeField(null=True, blank=True)
    reopened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reopened_timesheets",
    )
    reopen_reason = models.TextField(blank=True)

    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_timesheets",
    )

    rejected_at = models.DateTimeField(null=True, blank=True)
    rejected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="rejected_timesheets",
    )
    rejection_reason = models.TextField(blank=True)

    invoiced_at = models.DateTimeField(null=True, blank=True)
    invoiced_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="invoiced_timesheets",
    )

    quickbooks_exported_at = models.DateTimeField(null=True, blank=True)
    quickbooks_exported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="quickbooks_exported_timesheets",
    )

    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="deleted_timesheets",
    )
    delete_reason = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Provide meta behavior for this module."""
        constraints = [models.UniqueConstraint(fields=["employee", "week_start"], name="unique_employee_week_timesheet")]
        ordering = ["-week_start", "-created_at"]

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.employee} - week of {self.week_start}"

    def get_absolute_url(self):
        """Provide the get absolute url operation for this module."""
        return reverse("timesheet_detail", args=[self.pk])

    @property
    def can_edit(self):
        """Provide the can edit operation for this module."""
        return self.deleted_at is None and self.status in {self.Status.DRAFT, self.Status.REJECTED, self.Status.REOPENED}

    @property
    def can_submit(self):
        """Provide the can submit operation for this module."""
        return self.deleted_at is None and self.status in {self.Status.DRAFT, self.Status.REJECTED, self.Status.REOPENED}

    @property
    def can_reopen(self):
        """Provide the can reopen operation for this module."""
        return self.deleted_at is None and self.status == self.Status.SUBMITTED

    @property
    def is_locked(self):
        """Provide the is locked operation for this module."""
        return self.deleted_at is not None or self.status in {self.Status.SUBMITTED, self.Status.APPROVED, self.Status.EXPORTED_TO_QUICKBOOKS, self.Status.INVOICED, self.Status.VOID}

    @property
    def week_dates(self):
        """Provide the week dates operation for this module."""
        return [self.week_start + timedelta(days=offset) for offset in range(7)]

    def entry_count_for_date(self, work_date):
        """Provide the entry count for date operation for this module."""
        return self.entries.filter(work_date=work_date).count()

    @property
    def has_excel_overflow(self):
        """Provide the has excel overflow operation for this module."""
        return any(self.entry_count_for_date(work_date) > self.template_entries_per_day for work_date in self.week_dates)

    @property
    def can_export_excel(self):
        """Provide the can export excel operation for this module."""
        return not self.has_excel_overflow

    @property
    def open_url(self):
        """Provide the open url operation for this module."""
        if self.status in ("draft", "reopened"):
            return reverse("timesheet_edit", args=[self.pk])
        # end if
        return self.get_absolute_url()

    @property
    def is_editable(self):
        """Provide the is editable operation for this module."""
        return self.status in ("draft", "reopened")

class TimeEntry(models.Model):
    """Provide time entry behavior for this module."""
    timesheet = models.ForeignKey(Timesheet, on_delete=models.CASCADE, related_name="entries")
    work_date = models.DateField()
    row_order = models.PositiveSmallIntegerField(default=1)
    # Free-text job number as entered on the timesheet. This mirrors the Excel template
    # and lets users enter ad-hoc job numbers without first creating a Job record.
    job_number = models.CharField(max_length=50, blank=True)
    # Optional normalized Job link for admin/reporting lookups when the job already exists.
    job = models.ForeignKey(Job, on_delete=models.PROTECT, null=True, blank=True)
    work_code = models.ForeignKey(WorkCode, on_delete=models.PROTECT, null=True, blank=True)
    regular_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    overtime_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    doubletime_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    overnight_stay = models.BooleanField(default=False)
    description_prefix = models.ForeignKey(
        DescriptionPrefix,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="time_entries",
    )
    description = models.TextField(blank=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["work_date", "row_order", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["timesheet", "work_date", "row_order"],
                name="unique_timesheet_day_row",
            )
        ]

    @property
    def total_hours(self):
        """Provide the total hours operation for this module."""
        return self.regular_hours + self.overtime_hours + self.doubletime_hours

    @property
    def job_display(self):
        """Provide the job display operation for this module."""
        job_number = (self.job_number or "").strip()
        if job_number:
            return job_number
        if self.job_id:
            return self.job.job_number
        return ""

    @property
    def missing_work_code(self):
        """Job-related hours require a work code when submitting, not when saving."""
        return (
            self.work_code_id is None
            and bool(self.job_id or (self.job_number or "").strip())
            and any(hours > 0 for hours in (
                self.regular_hours, self.overtime_hours, self.doubletime_hours,
            ))
        )


class Expense(models.Model):
    """Provide expense behavior for this module."""
    time_entry = models.OneToOneField(TimeEntry, on_delete=models.CASCADE, related_name="expense")

    # Editable quantity. The dollar mileage reimbursement is calculated automatically
    # from miles * timesheet.mileage_rate and is not user editable.
    miles = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    mileage = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0, editable=False)

    per_diem_food = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0)
    air_fare = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0)
    hotel = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0)
    tolls_parking = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0)
    rental_car_fuel = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0)
    business_meals = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0)
    other_expense = MoneyField(max_digits=10, decimal_places=2, default_currency="USD", default=0)
    explanation_of_expenses = models.TextField(blank=True)

    def calculate_mileage(self):
        """Provide the calculate mileage operation for this module."""
        rate = self.time_entry.timesheet.mileage_rate or Decimal("0.720")
        return Money((self.miles or Decimal("0")) * rate, "USD")

    @property
    def daily_total(self):
        """Provide the daily total operation for this module."""
        return (
            self.mileage
            + self.per_diem_food
            + self.air_fare
            + self.hotel
            + self.tolls_parking
            + self.rental_car_fuel
            + self.business_meals
            + self.other_expense
        )

    def save(self, *args, **kwargs):
        """Recalculate editable expenses; never alter approved reimbursements."""
        locked_statuses = {
            Timesheet.Status.APPROVED,
            Timesheet.Status.EXPORTED_TO_QUICKBOOKS,
            Timesheet.Status.INVOICED,
        }
        if self.time_entry.timesheet.status in locked_statuses:
            raise ValueError("Mileage and expenses are locked after timesheet approval.")
        self.mileage = self.calculate_mileage()
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = set(update_fields) | {"mileage", "mileage_currency"}
        super().save(*args, **kwargs)



class PartEntry(models.Model):
    """Provide part entry behavior for this module."""
    time_entry = models.OneToOneField(
        TimeEntry,
        on_delete=models.CASCADE,
        related_name="part_entry",
        null=True,
        blank=True,
    )

    ee_stock_job_number = models.CharField(max_length=100, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    part_description_part_number = models.CharField(max_length=255, blank=True)
    additional_notes_for_customer = models.TextField(blank=True)
    reorder_part = models.BooleanField(default=False)

    class Meta:
        """Provide meta behavior for this module."""
        verbose_name = "Part entry"
        verbose_name_plural = "Part entries"

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.job_display} - {self.part_description_part_number}".strip(" -")

    @property
    def job_display(self):
        """Provide the job display operation for this module."""
        if self.ee_stock_job_number:
            return self.ee_stock_job_number
        if self.time_entry_id:
            return self.time_entry.job_display
        return ""

    @property
    def work_date(self):
        """Provide the work date operation for this module."""
        return self.time_entry.work_date if self.time_entry_id else None




class TimesheetReceipt(models.Model):
    """Provide timesheet receipt behavior for this module."""
    timesheet = models.ForeignKey(
        Timesheet,
        on_delete=models.CASCADE,
        related_name="receipts",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="uploaded_timesheet_receipts",
    )
    file = models.FileField(upload_to="timesheet_receipts/%Y/%m/")
    original_filename = models.CharField(max_length=255)
    description = models.CharField(max_length=255, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["-uploaded_at"]

    def __str__(self):
        """Provide the str operation for this module."""
        return self.original_filename

    def filename(self):
        """Provide the filename operation for this module."""
        return self.original_filename or self.file.name.split("/")[-1]


class TimesheetSubmissionArtifact(models.Model):
    """Provide timesheet submission artifact behavior for this module."""
    class FileType(models.TextChoices):
        """Provide file type behavior for this module."""
        EXCEL = "xlsx", "Excel Workbook"
        PDF = "pdf", "PDF Report"

    timesheet = models.ForeignKey(Timesheet, on_delete=models.CASCADE, related_name="submission_artifacts")
    file = models.FileField(upload_to="timesheet_submissions/")
    file_type = models.CharField(max_length=10, choices=FileType.choices)
    export_format = models.CharField(max_length=20, choices=Timesheet.ExportFormat.choices)
    # True when this artifact was generated as part of the official Submit and Download flow.
    # False when the user simply downloaded a draft/reopened/submitted timesheet copy.
    submitted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_timesheet_artifacts",
    )

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["-created_at"]

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.timesheet} - {self.file_type} - {self.created_at:%Y-%m-%d %H:%M}"

class TimesheetImport(models.Model):
    """Provide timesheet import behavior for this module."""
    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="timesheet_imports")
    uploaded_file = models.FileField(upload_to="timesheet_uploads/")
    imported_timesheet = models.ForeignKey(Timesheet, on_delete=models.SET_NULL, null=True, blank=True)
    imported_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=30, default="pending")
    message = models.TextField(blank=True)



class EmailConfiguration(models.Model):
    """Provide email configuration behavior for this module."""
    name = models.CharField(max_length=100, default="Default")
    from_email = models.EmailField(default="vw@gotoccs.com")
    reply_to_email = models.EmailField(default="admin@gotoccs.com", blank=True)

    smtp_host = models.CharField(max_length=255, default="smtp.office365.com")
    smtp_port = models.PositiveIntegerField(default=587)
    smtp_username = models.CharField(max_length=255, default="vw@gotoccs.com", blank=True)
    smtp_password = models.CharField(max_length=255, blank=True)
    use_tls = models.BooleanField(default=True)
    use_ssl = models.BooleanField(default=False)

    test_recipient = models.EmailField(blank=True)
    active = models.BooleanField(default=True)

    last_test_sent_at = models.DateTimeField(null=True, blank=True)
    last_test_success = models.BooleanField(null=True, blank=True)
    last_test_message = models.TextField(blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Provide meta behavior for this module."""
        verbose_name = "Email Configuration"
        verbose_name_plural = "Email Configuration"

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.name} ({self.from_email})"

    @classmethod
    def active_config(cls):
        """Provide the active config operation for this module."""
        return cls.objects.filter(active=True).order_by("-updated_at", "-pk").first()


class ApprovalNotificationRecipient(models.Model):
    """Provide approval notification recipient behavior for this module."""
    name = models.CharField(max_length=100, blank=True)
    email = models.EmailField(unique=True)
    active = models.BooleanField(default=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["email"]

    def __str__(self):
        """Provide the str operation for this module."""
        return self.name or self.email


class TimesheetSubmissionRecipient(models.Model):
    """Provide timesheet submission recipient behavior for this module."""
    email = models.EmailField(unique=True)
    active = models.BooleanField(default=True)

    def __str__(self):
        """Provide the str operation for this module."""
        return self.email

class TimesheetReopenRequest(models.Model):
    """Provide timesheet reopen request behavior for this module."""
    class Priority(models.TextChoices):
        """Provide priority behavior for this module."""
        HIGH = "high", "High"
        MEDIUM = "medium", "Medium"
        LOW = "low", "Low"
    # end class

    timesheet = models.ForeignKey(Timesheet, on_delete=models.CASCADE, related_name="reopen_requests")
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    supervisor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=[
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("denied", "Denied"),
    ], default="pending")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.LOW)
    decision_notes = models.TextField(blank=True)

    def approve(self, user, notes=""):
        """Provide the approve operation for this module."""
        self.status = "approved"
        self.decided_by = user
        self.decided_at = timezone.now()
        self.decision_notes = notes or ""
        self.save()

        self.timesheet.status = Timesheet.Status.REOPENED
        self.timesheet.save(update_fields=["status", "updated_at"])


    def reject(self, user, notes=""):
        """Provide the reject operation for this module."""
        self.status = "denied"
        self.decided_by = user
        self.decided_at = timezone.now()
        self.decision_notes = notes or ""
        self.save()

class BulkImportJob(models.Model):
    """Provide bulk import job behavior for this module."""
    STATUS_CHOICES = [("pending","Pending"),("running","Running"),("completed","Completed"),("failed","Failed")]

    employee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bulk_import_jobs")
    uploaded_zip = models.FileField(upload_to="bulk_imports/")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    total_files = models.PositiveIntegerField(default=0)
    processed_files = models.PositiveIntegerField(default=0)
    imported_files = models.PositiveIntegerField(default=0)
    failed_files = models.PositiveIntegerField(default=0)
    results_json = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

class EmailJob(models.Model):
    """Provide email job behavior for this module."""
    class JobType(models.TextChoices):
        """Provide job type behavior for this module."""
        TIMESHEET_APPROVED_ADMIN = (
            "timesheet_approved_admin",
            "Timesheet Approved - Admin",
        )
        TIMESHEET_APPROVED_EMPLOYEE = (
            "timesheet_approved_employee",
            "Timesheet Approved - Employee",
        )
        TIMESHEET_REJECTED_EMPLOYEE = (
            "timesheet_rejected_employee",
            "Timesheet Rejected - Employee",
        )
        TIMESHEET_SUBMITTED_SUPERVISOR = (
            "timesheet_submitted_supervisor",
            "Timesheet Submitted - Supervisor",
        )
        TIMESHEET_REOPEN_REQUEST = (
            "timesheet_reopen_request",
            "Timesheet Reopen Request",
        )
        TIMESHEET_REOPENED_ADMIN = (
            "timesheet_reopened_admin",
            "Timesheet Reopened - Admin",
        )
        TIMESHEET_REOPEN_APPROVED_EMPLOYEE = (
            "timesheet_reopen_approved_employee",
            "Timesheet Reopen Approved - Employee",
        )
        TIMESHEET_REOPEN_REJECTED_EMPLOYEE = (
            "timesheet_reopen_rejected_employee",
            "Timesheet Reopen Rejected - Employee",
        )

    class Status(models.TextChoices):
        """Provide status behavior for this module."""
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    job_type = models.CharField(
        max_length=50,
        choices=JobType.choices,
    )

    timesheet = models.ForeignKey(
        Timesheet,
        on_delete=models.CASCADE,
        related_name="email_jobs",
    )

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="timesheet_email_jobs",
    )

    payload = models.JSONField(
        default=dict,
        blank=True,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )

    attempts = models.PositiveIntegerField(default=0)

    next_attempt_at = models.DateTimeField(
        default=timezone.now,
        db_index=True,
    )

    last_error = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["created_at"]
        indexes = [
            models.Index(
                fields=["status", "next_attempt_at"],
                name="emailjob_due_idx",
            ),
        ]

    def __str__(self):
        """Provide the str operation for this module."""
        return (
            f"{self.get_job_type_display()} "
            f"for timesheet {self.timesheet_id} "
            f"({self.status})"
        )


class JobUserAlias(models.Model):
    """
    Maps a name found in the imported job list to a Django user.

    These mappings are learned by the interactive link_job_users command
    and reused on future runs.
    """

    source_name = models.CharField(max_length=255, unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="job_user_aliases",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Provide meta behavior for this module."""
        ordering = ["source_name"]
        verbose_name = "job user alias"
        verbose_name_plural = "job user aliases"

    def __str__(self):
        """Provide the str operation for this module."""
        return f"{self.source_name} -> {self.user.username}"