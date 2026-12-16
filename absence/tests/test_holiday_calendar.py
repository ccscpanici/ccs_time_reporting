"""Tests for the company holiday calendar and administrator adjustments."""

from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from absence.models import CompanyHolidayOverride
from absence.services.holiday_calendar import holidays_for_year
from absence.services.holiday_dates import standard_holidays
from accounts.models import EmployeeProfile
from timesheets.models import Timesheet


User = get_user_model()


class HolidayDateTests(TestCase):
    def test_2026_standard_dates(self):
        self.assertEqual(
            [day for _, _, day in standard_holidays(2026)],
            [date(2026, 1, 1), date(2026, 4, 3), date(2026, 5, 25),
             date(2026, 7, 4), date(2026, 9, 7), date(2026, 11, 26),
             date(2026, 11, 27), date(2026, 12, 24), date(2026, 12, 25),
             date(2026, 12, 31)],
        )

    def test_2027_moveable_dates(self):
        dates = {key: dt for key, _, dt in standard_holidays(2027)}
        self.assertEqual(dates["good_friday"], date(2027, 3, 26))
        self.assertEqual(dates["memorial_day"], date(2027, 5, 31))
        self.assertEqual(dates["labor_day"], date(2027, 9, 6))
        self.assertEqual(dates["thanksgiving"], date(2027, 11, 25))

    def test_weekend_and_floating_dates_can_be_overridden(self):
        holidays = {item.name: item for item in holidays_for_year(2026)}
        self.assertEqual(holidays["Independence Day"].actual_date, date(2026, 7, 4))
        self.assertIsNone(holidays["Independence Day"].observed_date)
        self.assertIsNone(holidays["Yearly Floating Holiday"].observed_date)
        CompanyHolidayOverride.objects.create(
            year=2026, holiday=CompanyHolidayOverride.Holiday.INDEPENDENCE_DAY,
            observed_date=date(2026, 7, 3),
        )
        CompanyHolidayOverride.objects.create(
            year=2026, holiday=CompanyHolidayOverride.Holiday.FLOATING,
            observed_date=date(2026, 10, 9),
        )
        holidays = {item.name: item for item in holidays_for_year(2026)}
        self.assertEqual(holidays["Independence Day"].observed_date, date(2026, 7, 3))
        self.assertEqual(holidays["Yearly Floating Holiday"].observed_date, date(2026, 10, 9))
        self.assertIsNone({item.name: item for item in holidays_for_year(2027)}["Yearly Floating Holiday"].observed_date)

    def test_invalid_override_year_or_far_date_rejected(self):
        for year, dt in [(1999, date(1999, 1, 1)), (2026, date(2027, 7, 1))]:
            with self.subTest(year=year, dt=dt):
                override = CompanyHolidayOverride(
                    year=year, holiday=CompanyHolidayOverride.Holiday.FLOATING, observed_date=dt,
                )
                with self.assertRaises(ValidationError):
                    override.full_clean()


class HolidayCalendarViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.employee = User.objects.create_user(username="holiday-employee")
        cls.other = User.objects.create_user(username="private-other")
        cls.admin = User.objects.create_superuser(username="holiday-admin", password="test")
        EmployeeProfile.objects.create(user=cls.employee, birthday=date(1990, 6, 15))
        EmployeeProfile.objects.create(user=cls.other, birthday=date(1980, 8, 22))

    def test_login_required(self):
        response = self.client.get(reverse("company_holidays"))
        self.assertEqual(response.status_code, 302)

    def test_employee_calendar_contains_only_own_birthday(self):
        self.client.force_login(self.employee)
        response = self.client.get(reverse("company_holidays"), {"year": 2026})
        self.assertContains(response, "Your Birthday")
        self.assertContains(response, "Jun 15, 2026")
        self.assertNotContains(response, "Aug 22, 2026")
        self.assertNotContains(response, "1990")
        self.assertNotContains(response, "private-other")
        self.assertNotContains(response, "Manage Observed Dates")
        self.assertEqual(Timesheet.objects.count(), 0)
        self.assertEqual(CompanyHolidayOverride.objects.count(), 0)

    def test_admin_link_and_read_only_calendar(self):
        self.client.force_login(self.admin)
        url = reverse("company_holidays")
        self.assertContains(self.client.get(url), "Manage Observed Dates")
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertEqual(self.client.get(url, {"year": "invalid"}).status_code, 400)

    def test_leap_birthday_not_invented_in_nonleap_year(self):
        self.employee.employee_profile.birthday = date(1992, 2, 29)
        self.employee.employee_profile.save(update_fields=["birthday"])
        own_birthday = next(item for item in holidays_for_year(2027, employee=self.employee) if item.personal)
        self.assertIsNone(own_birthday.display_date)
        self.assertIn("February 29", own_birthday.note)
        leap_birthday = next(item for item in holidays_for_year(2028, employee=self.employee) if item.personal)
        self.assertEqual(leap_birthday.display_date, date(2028, 2, 29))

    def test_normal_employee_cannot_modify_observed_dates(self):
        self.client.force_login(self.employee)
        url = reverse("admin:absence_companyholidayoverride_add")
        response = self.client.post(url, {"year": 2027, "holiday": "floating", "observed_date": "2027-04-06"})
        self.assertNotEqual(response.status_code, 200)
        self.assertEqual(CompanyHolidayOverride.objects.count(), 0)
