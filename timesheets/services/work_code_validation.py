"""Submission-only work code validation for job-related time entries."""

from django.db.models import Q


class MissingWorkCodeError(ValueError):
    """A submission was blocked by one or more uncoded job-hour entries."""


def missing_work_code_entries(timesheet):
    """Return every saved job/hour row that needs a work code before submission."""
    candidates = timesheet.entries.filter(work_code__isnull=True).filter(
        Q(regular_hours__gt=0) | Q(overtime_hours__gt=0) | Q(doubletime_hours__gt=0)
    ).select_related("job").order_by("work_date", "row_order", "pk")
    return [entry for entry in candidates if entry.missing_work_code]


def validate_timesheet_work_codes(timesheet):
    """Prevent submission, without modifying entries or restricting draft saves."""
    missing = missing_work_code_entries(timesheet)
    if missing:
        raise MissingWorkCodeError(
            f"Work code required before submission: {len(missing)} "
            f"time entr{'y' if len(missing) == 1 else 'ies'} with job hours "
            "missing a work code. Edit the highlighted rows and try again."
        )
