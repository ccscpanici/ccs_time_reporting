"""Regression coverage for the employee-facing Home dashboard."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from timesheets.models import Timesheet


class HomeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.employee = get_user_model().objects.create_user(
            username="home-employee", password="test-password"
        )

    def test_home_requires_login(self):
        self.assertRedirects(
            self.client.get(reverse("home")), f"{reverse('login')}?next=/"
        )

    def test_standard_employee_can_view_updates_and_shortcuts(self):
        self.client.force_login(self.employee)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "ccs/home.html")
        for text in (
            "Recent Updates",
            "Work code validation",
            "December 16, 2026",
            "Weekly expense totals",
            "Upcoming Improvements",
            "Company holiday calendar",
        ):
            self.assertContains(response, text)
        for route in ("timesheet_today", "timesheet_yesterday", "timesheet_list"):
            self.assertContains(response, f'href="{reverse(route)}"')
        self.assertContains(response, 'aria-current="page"')
        self.assertContains(response, 'href="/"', count=1)
        self.assertContains(
            response,
            '<a class="navbar-brand fw-bold" href="/" '
            'aria-label="CCS Time Reporting, Home" title="Home" '
            'aria-current="page">CCS Time Reporting</a>',
            html=True,
        )
        self.assertEqual(Timesheet.objects.count(), 0)

    def test_home_is_default_login_destination(self):
        response = self.client.post(
            reverse("login"),
            {"username": self.employee.username, "password": "test-password"},
        )
        self.assertRedirects(response, reverse("home"))

    def test_explicit_login_next_destination_is_preserved(self):
        destination = reverse("timesheet_list")
        response = self.client.post(
            reverse("login") + "?next=" + destination,
            {"username": self.employee.username, "password": "test-password"},
        )
        self.assertRedirects(response, destination)

    def test_home_navigation_is_available_from_timesheet_list(self):
        self.client.force_login(self.employee)
        response = self.client.get(reverse("timesheet_list"))
        self.assertContains(response, 'href="/"', count=1)
        self.assertContains(
            response,
            '<a class="navbar-brand fw-bold" href="/" '
            'aria-label="CCS Time Reporting, Home" title="Home">'
            'CCS Time Reporting</a>',
            html=True,
        )

    def test_home_does_not_accept_post(self):
        self.client.force_login(self.employee)
        self.assertEqual(self.client.post(reverse("home")).status_code, 405)

    def test_empty_release_notes_and_roadmap(self):
        self.client.force_login(self.employee)
        with patch("ccs.views.RELEASE_NOTES", ()), patch(
            "ccs.views.PLANNED_UPDATES", ()
        ), patch("ccs.views.IN_PROGRESS_UPDATES", ()):
            response = self.client.get(reverse("home"))
        self.assertContains(response, "No recent updates have been published.")
        self.assertContains(response, "No upcoming improvements are listed.")

    def test_in_progress_is_distinct_from_planned_work(self):
        self.client.force_login(self.employee)
        with patch("ccs.views.IN_PROGRESS_UPDATES", ("Test improvement",)):
            response = self.client.get(reverse("home"))
        self.assertContains(response, "In progress")
        self.assertContains(response, "Test improvement")
        self.assertContains(response, "Planned")

    def test_release_notes_are_escaped(self):
        self.client.force_login(self.employee)
        notes = ({"heading": "Test", "updates": (
            {"title": "<script>alert(1)</script>", "description": "Example"},
        )},)
        with patch("ccs.views.RELEASE_NOTES", notes):
            response = self.client.get(reverse("home"))
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(response, "<script>alert(1)</script>")
