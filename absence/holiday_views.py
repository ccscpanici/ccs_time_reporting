"""Employee-facing annual company holiday calendar."""

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_safe

from absence.services.holiday_calendar import holidays_for_year, MIN_YEAR, MAX_YEAR


@login_required
@require_safe
def company_holidays(request):
    current_year = timezone.localdate().year
    try:
        year = int(request.GET.get("year", current_year))
        if not MIN_YEAR <= year <= MAX_YEAR:
            raise ValueError
    except (TypeError, ValueError):
        return HttpResponseBadRequest("Choose a year between 2000 and 2099.")
    return render(request, "absence/holidays.html", {
        "holidays": holidays_for_year(year, employee=request.user),
        "year": year,
        "min_year": MIN_YEAR,
        "max_year": MAX_YEAR,
        "previous_year": year - 1 if year > MIN_YEAR else None,
        "next_year": year + 1 if year < MAX_YEAR else None,
        "today": timezone.localdate(),
        "can_configure": request.user.is_staff and request.user.has_perm("absence.change_companyholidayoverride"),
    })
