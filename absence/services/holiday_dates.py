"""CCS's standard company holiday calendar.

Actual dates and observed dates are separate: a change in an observed date
must never change the holiday's identity or original calendar year.
"""

from datetime import date, timedelta


def easter_sunday(year):
    """Calculate Gregorian Easter using the Meeus/Jones/Butcher algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def nth_weekday(year, month, weekday, occurrence):
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (occurrence - 1))


def standard_holidays(year):
    """Return the ten company-wide holidays, in calendar order."""
    may_end = date(year, 5, 31)
    thanksgiving = nth_weekday(year, 11, 3, 4)

    return (
        ("new_years_day", "New Year's Day", date(year, 1, 1)),
        ("good_friday", "Good Friday", easter_sunday(year) - timedelta(days=2)),
        ("memorial_day", "Memorial Day", may_end - timedelta(days=may_end.weekday())),
        ("independence_day", "Independence Day", date(year, 7, 4)),
        ("labor_day", "Labor Day", nth_weekday(year, 9, 0, 1)),
        ("thanksgiving", "Thanksgiving Day", thanksgiving),
        ("day_after_thanksgiving", "Day After Thanksgiving", thanksgiving + timedelta(days=1)),
        ("christmas_eve", "Christmas Eve", date(year, 12, 24)),
        ("christmas_day", "Christmas Day", date(year, 12, 25)),
        ("new_years_eve", "New Year's Eve", date(year, 12, 31)),
    )
