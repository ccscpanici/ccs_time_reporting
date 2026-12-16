"""Preview and create annual batches of monthly recurring support jobs.

Existing jobs are deliberately not updated, even if their description,
status, customer or assignments differ from the configured series.
"""

from calendar import month_name
from dataclasses import dataclass
import hashlib
import json

from django.db import transaction
from django.db.models.functions import Upper

from timesheets.models import Job, RecurringJobSeries


MIN_YEAR = 2000
MAX_YEAR = 2099


@dataclass(frozen=True)
class RecurringJobCandidate:
    series: RecurringJobSeries
    number: str
    month: int
    description: str
    existing_number: str = ""
    blocked_reason: str = ""

    @property
    def status(self):
        if self.existing_number:
            return "Already exists"
        if self.blocked_reason:
            return self.blocked_reason
        return "Will create"


def recurring_job_number(prefix, year, month):
    """Return the canonical uppercase PREFIXYYMM job number."""
    if not MIN_YEAR <= year <= MAX_YEAR or not 1 <= month <= 12:
        raise ValueError("Choose a year from 2000 to 2099 and a month from 1 to 12.")
    return f"{prefix.strip().upper()}{year % 100:02d}{month:02d}"


def recurring_job_description(series, year, month):
    """Substitute documented tokens without evaluating arbitrary expressions."""
    return (
        series.description
        .replace("{month}", month_name[month])
        .replace("{year}", str(year))
        .replace("{mm}", f"{month:02d}")
    )


def preview_recurring_jobs(year, *, lock=False):
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise ValueError("Choose a year from 2000 to 2099.")
    series_qs = RecurringJobSeries.objects.filter(enabled=True).order_by("prefix")
    if lock:
        series_qs = series_qs.select_for_update()
    # Materialize the locked rows before reading related customers. PostgreSQL
    # cannot lock nullable rows on the far side of an outer join.
    series_list = list(series_qs)
    numbers = [recurring_job_number(series.prefix, year, month)
               for series in series_list for month in range(1, 13)]
    existing = dict(Job.objects.annotate(canonical=Upper("job_number"))
                    .filter(canonical__in=numbers)
                    .order_by("job_number").values_list("canonical", "job_number"))
    candidates = []
    for series in series_list:
        for month in range(1, 13):
            number = recurring_job_number(series.prefix, year, month)
            description = recurring_job_description(series, year, month)
            if not series.customer.active:
                blocked_reason = "Inactive customer"
            elif len(description) > Job._meta.get_field("description").max_length:
                blocked_reason = "Description too long"
            else:
                blocked_reason = ""
            candidates.append(RecurringJobCandidate(
                series=series, number=number, month=month, description=description,
                existing_number=existing.get(number, ""), blocked_reason=blocked_reason,
            ))
    return candidates


class StaleRecurringJobPreview(ValueError):
    """The approved plan no longer matches the available records."""


def preview_fingerprint(year, candidates):
    """Capture all creation defaults and current existence/blocked decisions."""
    plan = [
        (
            row.number, row.month, row.series.pk, row.series.customer_id,
            row.description, row.series.work_type, row.series.job_type,
            row.series.location, row.existing_number, row.blocked_reason,
        )
        for row in candidates
    ]
    return hashlib.sha256(json.dumps([year, plan], ensure_ascii=False).encode()).hexdigest()


@transaction.atomic
def generate_recurring_jobs(year, *, expected_fingerprint=None):
    """Create only missing jobs, serializing concurrent runs per series."""
    candidates = preview_recurring_jobs(year, lock=True)
    if expected_fingerprint is not None and expected_fingerprint != preview_fingerprint(year, candidates):
        raise StaleRecurringJobPreview("The preview changed. Review the updated plan before running again.")
    created = 0
    skipped = 0
    blocked = 0
    for candidate in candidates:
        if candidate.existing_number:
            skipped += 1
            continue
        if candidate.blocked_reason:
            blocked += 1
            continue
        was_created = create_candidate(candidate, year)
        created += int(was_created)
        skipped += int(not was_created)
    return {"created": created, "skipped": skipped, "blocked": blocked}


def create_candidate(candidate, year):
    series = candidate.series
    # This is intentionally get_or_create rather than update_or_create.
    _, was_created = Job.objects.get_or_create(
        job_number=candidate.number,
        defaults={
            "customer": series.customer,
            "description": candidate.description,
            "year": year,
            "job_month": candidate.month,
            "job_status": Job.STATUS_ACTIVE,
            "active": True,
            "work_type": series.work_type,
            "job_type": series.job_type,
            "location": series.location,
        },
    )
    return was_created
