"""Shared application landing page."""

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_safe

from .home_updates import IN_PROGRESS_UPDATES, PLANNED_UPDATES, RELEASE_NOTES


@login_required
@require_safe
def home(request):
    """Display employee-facing updates and shortcuts without editing timesheets."""
    return render(
        request,
        "ccs/home.html",
        {
            "latest_release": RELEASE_NOTES[0] if RELEASE_NOTES else None,
            "previous_releases": RELEASE_NOTES[1:],
            "in_progress_updates": IN_PROGRESS_UPDATES,
            "planned_updates": PLANNED_UPDATES,
        },
    )
