"""HTTP-level financial access regression tests."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from accounts.models import CompanyOverhead, EmployeeFinancialProfile, EmployeeProfile
from timesheets.models import Customer


class FinancialAccessTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(username="financial_staff", is_staff=True)
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label__in=["accounts", "timesheets"],
            content_type__model__in=["customer", "companyoverhead", "employeefinancialprofile"],
        ))
        self.customer = Customer.objects.create(name="Restricted rate", customer_billing_rate=Decimal("173.25"))
        employee, _ = EmployeeProfile.objects.get_or_create(user=self.staff)
        self.profile, _ = EmployeeFinancialProfile.objects.get_or_create(employee=employee)
        self.overhead = CompanyOverhead.objects.create(name="Restricted overhead", amount=1000, frequency="monthly", effective_start=date(2026, 1, 1))
        self.client.force_login(self.staff)

    def test_customer_rate_hidden_and_forged_post_ignored(self):
        url = reverse("admin:timesheets_customer_change", args=[self.customer.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="customer_billing_rate"')
        self.assertNotContains(response, "173.25")
        self.assertNotContains(self.client.get(reverse("admin:timesheets_customer_changelist")), "173.25")
        response = self.client.post(url, {"name": "Renamed customer", "active": "on", "customer_billing_rate": "1.00", "_save": "Save"})
        self.assertEqual(response.status_code, 302)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.name, "Renamed customer")
        self.assertEqual(self.customer.customer_billing_rate, Decimal("173.25"))

    def test_restricted_admin_endpoints_deny_staff_with_model_permissions(self):
        for model, obj in (("companyoverhead", self.overhead), ("employeefinancialprofile", self.profile)):
            for action in ("changelist", "add", "change", "delete"):
                args = [obj.pk] if action in ("change", "delete") else []
                url = reverse(f"admin:accounts_{model}_{action}", args=args)
                with self.subTest(model=model, action=action):
                    self.assertEqual(self.client.get(url).status_code, 403)
                    self.assertEqual(self.client.post(url, {"post": "yes", "annual_salary": "1", "amount": "1"}).status_code, 403)
