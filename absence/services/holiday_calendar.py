"""Read-only calendar assembled from standard dates and yearly overrides."""

from dataclasses import dataclass
from datetime import date

from accounts.models import EmployeeProfile
from absence.models import CompanyHolidayOverride
from absence.services.holiday_dates import standard_holidays


MIN_YEAR = 2000
MAX_YEAR = 2099


@dataclass(frozen=True)
class Holiday:
    name: str
    actual_date: date | None
    observed_date: date | None
    personal: bool = False
    note: str = ""

    @property
    def display_date(self):
        return self.observed_date or self.actual_date


def holidays_for_year(year, *, employee=None):
    """Return the company schedule plus the signed-in employee's own birthday.

    A birthday is projected into the selected year without exposing the
    original birthday year, or information about any other employee.
    """
    if not MIN_YEAR <= year <= MAX_YEAR:
        raise ValueError("Choose a year between 2000 and 2099.")
    overrides = {
        override.holiday: override
        for override in CompanyHolidayOverride.objects.filter(year=year)
    }
    rows = []
    for key, name, actual_date in standard_holidays(year):
        override = overrides.get(key)
        if override:
            rows.append(Holiday(name, actual_date, override.observed_date))
        elif actual_date.weekday() >= 5:
            rows.append(Holiday(name, actual_date, None, note="Observed date not set"))
        else:
            rows.append(Holiday(name, actual_date, actual_date))
    floating = overrides.get(CompanyHolidayOverride.Holiday.FLOATING)
    rows.append(Holiday(
        "Yearly Floating Holiday", None,
        floating.observed_date if floating else None,
        note="" if floating else "Date to be determined",
    ))
    if employee is not None:
        birthday = EmployeeProfile.objects.filter(user=employee).values_list("birthday", flat=True).first()
        if birthday:
            try:
                anniversary = date(year, birthday.month, birthday.day)
            except ValueError:  # February 29 in a non-leap year; don't invent an observed date.
                anniversary = None
            rows.append(Holiday(
                "Your Birthday", anniversary,
                anniversary if anniversary and anniversary.weekday() < 5 else None,
                personal=True,
                note=(
                    "February 29 birthday; observed date to be arranged" if not anniversary
                    else "Observed date to be arranged" if anniversary.weekday() >= 5
                    else ""
                ),
            ))
        else:
            rows.append(Holiday("Your Birthday", None, None, personal=True, note="Birthday not on file"))
    return sorted(rows, key=lambda row: (row.display_date or date.max, row.name))
