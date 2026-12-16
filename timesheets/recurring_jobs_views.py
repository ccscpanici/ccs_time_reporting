"""Management-only recurring job generation screen."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core import signing
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from timesheets.permissions import is_management_staff
from timesheets.services.recurring_jobs import (
    MAX_YEAR, MIN_YEAR, StaleRecurringJobPreview, generate_recurring_jobs, preview_recurring_jobs,
    preview_fingerprint,
)


@login_required
@require_http_methods(["GET", "POST"])
def recurring_jobs(request):
    if not request.user.is_active or not is_management_staff(request.user):
        raise PermissionDenied

    current_year = timezone.localdate().year
    raw_year = (request.POST if request.method == "POST" else request.GET).get("year", current_year)
    try:
        year = int(raw_year)
        if not MIN_YEAR <= year <= MAX_YEAR:
            raise ValueError
    except (TypeError, ValueError):
        return HttpResponseBadRequest("Choose a year between 2000 and 2099.")

    if request.method == "POST":
        if request.POST.get("confirm") != "yes" or "year" not in request.POST:
            return HttpResponseBadRequest("Confirm the selected year before creating jobs.")
        try:
            preview = signing.loads(request.POST.get("preview_token", ""), salt="recurring-jobs-preview", max_age=1800)
            if preview["year"] != year or preview["user"] != request.user.pk:
                raise signing.BadSignature
        except (signing.BadSignature, TypeError, KeyError):
            messages.error(request, "Preview expired or missing. Review the current preview before running.")
            return redirect(f"{reverse('recurring_jobs')}?year={year}")
        try:
            result = generate_recurring_jobs(year, expected_fingerprint=preview["fingerprint"])
        except StaleRecurringJobPreview as exc:
            messages.warning(request, str(exc))
            return redirect(f"{reverse('recurring_jobs')}?year={year}")
        messages.success(request, (
            f"{year}: Created {result['created']} jobs; "
            f"skipped {result['skipped']} existing jobs; "
            f"{result['blocked']} blocked. Existing jobs were not modified."
        ))
        return redirect(f"{reverse('recurring_jobs')}?year={year}")

    candidates = preview_recurring_jobs(year)
    existing_count = sum(bool(candidate.existing_number) for candidate in candidates)
    blocked_count = sum(bool(candidate.blocked_reason) and not candidate.existing_number for candidate in candidates)
    create_count = len(candidates) - existing_count - blocked_count
    return render(request, "timesheets/jobs/recurring.html", {
        "year": year, "current_year": current_year,
        "min_year": MIN_YEAR, "max_year": MAX_YEAR,
        "preview_token": signing.dumps(
            {"year": year, "user": request.user.pk, "fingerprint": preview_fingerprint(year, candidates)},
            salt="recurring-jobs-preview",
        ),
        "candidates": candidates, "existing_count": existing_count,
        "blocked_count": blocked_count, "create_count": create_count,
        "can_configure_series": request.user.is_staff and request.user.has_perm("timesheets.change_recurringjobseries"),
    })
