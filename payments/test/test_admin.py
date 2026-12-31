from unittest.mock import Mock
from types import SimpleNamespace
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.admin.sites import AdminSite
from django.test import TestCase, RequestFactory
from django.utils import timezone

from payments.admin import PaymentReconciliationAdmin, PaymentReconciliationAdminForm
from payments.models import PaymentReconciliation, Payment
from orders.models import Order


class PaymentReconciliationAdminFormTests(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            email="adminform@example.com",
            password="TestPassword123!",
        )

        self.order = Order.objects.create(
            user=self.user,
            total_amount=Decimal("90.00"),
            status=Order.Status.PENDING,
        )

        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("90.00"),
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            provider_checkout_id="chk_admin123",
        )

        self.data = {
            "payment": self.payment.pk,
            "reason": PaymentReconciliation.Reason.LATE_PAYMENT,
            "status": PaymentReconciliation.Status.RESOLVED,
            "description": "Late payment received.",
            "resolution_notes": "Manual refund completed in Asaas.",
        }

    def test_01(self):
        """Resolved reconciliation requires resolution notes."""

        self.data["resolution_notes"] = ""

        form = PaymentReconciliationAdminForm(data=self.data)

        self.assertFalse(form.is_valid())
        self.assertIn(
            "Resolution notes are required when resolving a reconciliation.",
            str(form.errors),
        )

    def test_02(self):
        """Resolved reconciliation accepts resolution notes."""

        form = PaymentReconciliationAdminForm(data=self.data)

        self.assertTrue(form.is_valid(), form.errors)

    def test_03(self):
        """Pending reconciliation does not require resolution notes."""

        self.data["status"] = PaymentReconciliation.Status.PENDING
        self.data["resolution_notes"] = ""

        form = PaymentReconciliationAdminForm(data=self.data)

        self.assertTrue(form.is_valid(), form.errors)

class PaymentReconciliationAdminBehaviorTests(TestCase):

    def setUp(self):
        self.model_admin = PaymentReconciliationAdmin(
            PaymentReconciliation,
            AdminSite(),
        )

        self.request = RequestFactory().get("/admin/")

    def test_04(self):
        """Resolving reconciliation automatically sets resolved_at."""

        obj = SimpleNamespace(
            status=PaymentReconciliation.Status.RESOLVED,
            resolved_at=None,
            save=Mock(),
        )

        self.model_admin.save_model(
            self.request, obj, None, True
        )

        self.assertIsNotNone(obj.resolved_at)
        self.assertIsInstance(obj.resolved_at, timezone.datetime)
        obj.save.assert_called_once()

    def test_05(self):
        """Pending reconciliation clears resolved_at."""

        obj = SimpleNamespace(
            status=PaymentReconciliation.Status.PENDING,
            resolved_at=timezone.now(),
            save=Mock(),
        )

        self.model_admin.save_model(
            self.request, obj, None, True
        )

        self.assertIsNone(obj.resolved_at)
        obj.save.assert_called_once()

    def test_06(self):
        """Existing resolved_at is preserved."""

        original_date = timezone.now()

        obj = SimpleNamespace(
            status=PaymentReconciliation.Status.RESOLVED,
            resolved_at=original_date,
            save=Mock(),
        )

        self.model_admin.save_model(
            self.request, obj, None, True
        )

        self.assertEqual(obj.resolved_at, original_date)
        obj.save.assert_called_once()

    def test_07(self):
        """User without staff permissions cannot access admin."""

        User = get_user_model()

        user = User.objects.create_user(
            email="regular@example.com",
            password="TestPassword123!",
        )

        self.request.user = user

        self.assertFalse(admin.site.has_permission(self.request))
        self.assertFalse(
            self.model_admin.has_view_permission(self.request)
        )
        self.assertFalse(
            self.model_admin.has_change_permission(self.request)
        )

    def test_08(self):
        """Authorized staff user can view and edit reconciliations."""

        User = get_user_model()

        user = User.objects.create_user(
            email="staff@example.com",
            password="TestPassword123!",
            is_staff=True,
        )

        permissions = Permission.objects.filter(
            content_type__app_label="payments",
            codename__in=[
                "view_paymentreconciliation",
                "change_paymentreconciliation",
            ],
        )

        user.user_permissions.add(*permissions)

        self.request.user = user

        self.assertTrue(admin.site.has_permission(self.request))
        self.assertTrue(
            self.model_admin.has_view_permission(self.request)
        )
        self.assertTrue(
            self.model_admin.has_change_permission(self.request)
        )

    def test_09(self):
        """Occurrence fields are read-only in admin."""

        readonly_fields = self.model_admin.get_readonly_fields(
            self.request
        )

        self.assertIn("payment", readonly_fields)
        self.assertIn("reason", readonly_fields)
        self.assertIn("description", readonly_fields)
        self.assertIn("created_at", readonly_fields)
        self.assertIn("resolved_at", readonly_fields)

    def test_10(self):
        """Resolving reconciliation persists resolved_at in database."""

        from decimal import Decimal
        from django.contrib.auth import get_user_model
        from orders.models import Order
        from payments.models import Payment

        user = get_user_model().objects.create_user(
            email="adminresolve@example.com",
            password="TestPassword123!",
        )

        order = Order.objects.create(
            user=user,
            total_amount=Decimal("90.00"),
            status=Order.Status.PENDING,
        )

        payment = Payment.objects.create(
            order=order,
            amount=Decimal("90.00"),
        )

        reconciliation = PaymentReconciliation.objects.create(
            payment=payment,
            reason=PaymentReconciliation.Reason.LATE_PAYMENT,
            description="Late payment received.",
        )

        reconciliation.status = PaymentReconciliation.Status.RESOLVED
        reconciliation.resolution_notes = "Manual refund completed."

        self.model_admin.save_model(
            self.request,
            reconciliation,
            None,
            True,
        )

        reconciliation.refresh_from_db()

        self.assertEqual(
            reconciliation.status,
            PaymentReconciliation.Status.RESOLVED,
        )
        self.assertIsNotNone(reconciliation.resolved_at)
        self.assertEqual(
            reconciliation.resolution_notes,
            "Manual refund completed.",
        )

    def test_11(self):
        """Returning reconciliation to pending clears resolved_at in database."""

        from decimal import Decimal
        from django.contrib.auth import get_user_model
        from orders.models import Order
        from payments.models import Payment

        user = get_user_model().objects.create_user(
            email="adminpending@example.com",
            password="TestPassword123!",
        )

        order = Order.objects.create(
            user=user,
            total_amount=Decimal("90.00"),
            status=Order.Status.PENDING,
        )

        payment = Payment.objects.create(
            order=order,
            amount=Decimal("90.00"),
        )

        reconciliation = PaymentReconciliation.objects.create(
            payment=payment,
            reason=PaymentReconciliation.Reason.LATE_PAYMENT,
            status=PaymentReconciliation.Status.RESOLVED,
            description="Late payment received.",
            resolution_notes="Manual refund completed.",
            resolved_at=timezone.now(),
        )

        reconciliation.status = PaymentReconciliation.Status.PENDING

        self.model_admin.save_model(
            self.request,
            reconciliation,
            None,
            False,
        )

        reconciliation.refresh_from_db()

        self.assertEqual(
            reconciliation.status,
            PaymentReconciliation.Status.PENDING,
        )
        self.assertIsNone(reconciliation.resolved_at)

    def test_12(self):
        """Non-staff user cannot access reconciliation admin change page."""

        from django.contrib.auth import get_user_model
        from django.urls import reverse

        user = get_user_model().objects.create_user(
            email="unauthorized@example.com",
            password="TestPassword123!",
        )

        self.client.force_login(user)

        url = reverse(
            "admin:payments_paymentreconciliation_change",
            args=[1],
        )

        response = self.client.get(url)

        self.assertIn(response.status_code, (302, 403))