"""Process due monthly jobs using the same series locks as manual generation."""
from datetime import date
import logging

from django.db import transaction
from django.db.models.functions import Upper
from django.utils import timezone

from timesheets.models import Job, RecurringJobSeries
from timesheets.services.recurring_jobs import (
    RecurringJobCandidate, recurring_job_number, recurring_job_description,
    create_candidate,
)

logger = logging.getLogger(__name__)


def next_month(due):
    return date(due.year + (due.month == 12), due.month % 12 + 1, 1)


@transaction.atomic
def process_one(pk, today):
    series = RecurringJobSeries.objects.select_for_update().filter(pk=pk).first()
    if not series or not series.enabled or not series.auto_generate:
        return None
    due = series.auto_generate_date
    if due and due > today:
        return None
    series.last_generation_attempt = timezone.now()
    status = "failed"
    if not due or due.day != 1 or not 2000 <= due.year <= 2099:
        message = "Invalid or missing scheduled date"
    else:
        number = recurring_job_number(series.prefix, due.year, due.month)
        description = recurring_job_description(series, due.year, due.month)
        existing = Job.objects.annotate(canonical=Upper("job_number")).filter(canonical=number).exists()
        if existing:
            status, message = "success", f"{number}: already exists; preserved"
        elif not series.customer.active:
            message = f"{number}: inactive customer"
        elif len(description) > Job._meta.get_field("description").max_length:
            message = f"{number}: description too long"
        else:
            candidate = RecurringJobCandidate(series, number, due.month, description)
            created = create_candidate(candidate, due.year)
            status, message = "success", f"{number}: {'created' if created else 'already exists; preserved'}"
        if status == "success":
            series.last_auto_generation = timezone.now()
            series.auto_generate_date = next_month(due)
            if series.auto_generate_date.year > 2099:
                series.auto_generate = False
                series.auto_generate_date = None
                message += "; schedule exhausted"
    series.last_generation_status = status
    series.last_generation_message = message
    series.save(update_fields=["last_generation_attempt", "last_auto_generation", "last_generation_status", "last_generation_message", "auto_generate_date", "auto_generate"])
    return status, message


def process_recurring_jobs(today=None):
    today = today or timezone.localdate()
    results = []
    ids = list(RecurringJobSeries.objects.filter(enabled=True, auto_generate=True).order_by("prefix").values_list("pk", flat=True))
    for pk in ids:
        # Each month commits independently. Limit catch-up to 12 months per run.
        for _ in range(12):
            try:
                result = process_one(pk, today)
            except Exception:
                logger.exception("Automatic recurring generation failed for series %s", pk)
                # Do not overwrite a concurrent successful attempt after rollback.
                results.append(("failed", f"Series {pk}: unexpected error; see journal"))
                break
            if result is None:
                break
            results.append(result)
            if result[0] == "failed":
                break
    return results
