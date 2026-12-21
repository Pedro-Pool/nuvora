from decimal import Decimal

from rest_framework import status
from rest_framework.test import APITestCase

from orders.models import Order
from payments.models import Payment, PaymentOutbox
from users.models import User
from django.db import IntegrityError, transaction

class PaymentAPITest(APITestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            first_name='John',
            last_name='Doe',
            email='payment@email.com',
            password='password123'
        )
        self.client.force_authenticate(user=self.user)

        self.order = Order.objects.create(
            user=self.user,
            total_amount=Decimal("99.90"),
        )

        self.url = "/api/payments/"

    def test_01(self):
        """Should create pending payment and outbox event."""

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['status'], Payment.Status.PENDING)
        self.assertEqual(response.data['checkout_status'], Payment.CheckoutStatus.QUEUED)
        self.assertEqual(Decimal(response.data['amount']), Decimal("99.90"))

        payment = Payment.objects.get(order=self.order)

        self.assertTrue(
            PaymentOutbox.objects.filter(
                payment=payment,
                status=PaymentOutbox.Status.PENDING
            ).exists()
        )

    def test_02(self):
        """Payment amount comes from order."""

        response = self.client.post(
            self.url,
            {"order": self.order.id, "amount": "1.00"},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(Decimal(response.data["amount"]), Decimal("99.90"))

    def test_03(self):
        """Cannot create payment for another user's order."""

        other_user = User.objects.create_user(
            first_name='Other',
            last_name='Doe',
            email='other@email.com',
            password='password123'
        )

        other_order = Order.objects.create(
            user=other_user,
            total_amount=Decimal("50.00"),
        )

        response = self.client.post(
            self.url,
            {"order": other_order.id},
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(PaymentOutbox.objects.count(), 0)

    def test_04(self):
        """List only own payments."""

        Payment.objects.create(
            order=self.order,
            amount=Decimal("99.90"),
        )

        other_user = User.objects.create_user(
            first_name='Other',
            last_name='Doe',
            email='other@email.com',
            password='password123'
        )

        other_order = Order.objects.create(
            user=other_user,
            total_amount=Decimal("50.00"),
        )

        Payment.objects.create(
            order=other_order,
            amount=Decimal("50.00"),
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['order'], self.order.id)

    def test_05(self):
        """Get own payment detail."""

        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("99.90"),
        )

        response = self.client.get(f"{self.url}{payment.id}/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], payment.id)

    def test_06(self):
        """Cannot get another user's payment detail."""

        other_user = User.objects.create_user(
            first_name='Other',
            last_name='Doe',
            email='other@email.com',
            password='password123'
        )

        other_order = Order.objects.create(
            user=other_user,
            total_amount=Decimal("50.00"),
        )

        payment = Payment.objects.create(
            order=other_order,
            amount=Decimal("50.00"),
        )

        response = self.client.get(f"{self.url}{payment.id}/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_07(self):
        """Cannot create duplicate pending payment."""

        first_response = self.client.post(
            self.url,
            {"order": self.order.id},
            format='json'
        )

        second_response = self.client.post(
            self.url,
            {"order": self.order.id},
            format='json'
        )

        self.assertEqual(first_response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(second_response.status_code, status.HTTP_409_CONFLICT)

        self.assertEqual(
            Payment.objects.filter(
                order=self.order,
                status=Payment.Status.PENDING
            ).count(),
            1
        )

        self.assertEqual(
            PaymentOutbox.objects.filter(payment__order=self.order).count(),
            1
        )

    def test_08(self):
        """Can retry after failed payment."""

        Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            status=Payment.Status.FAILED,
        )

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)

        self.assertEqual(
            Payment.objects.filter(
                order=self.order,
                status=Payment.Status.PENDING
            ).count(),
            1
        )

        self.assertEqual(
            PaymentOutbox.objects.filter(payment__order=self.order).count(),
            1
        )

    def test_09(self):
        """Client cannot approve payment."""

        response = self.client.post(
            self.url,
            {
                "order": self.order.id,
                "status": Payment.Status.APPROVED,
                "amount": "1.00",
                "provider": Payment.Provider.MANUAL
            },
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)

        payment = Payment.objects.get(order=self.order)

        self.assertEqual(payment.status, Payment.Status.PENDING)
        self.assertEqual(payment.amount, self.order.total_amount)
        self.assertEqual(payment.provider, Payment.Provider.ASAAS)

    def test_10(self):
        """Cannot create payment for canceled order."""

        self.order.status = Order.Status.CANCELED
        self.order.save(update_fields=['status'])

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(PaymentOutbox.objects.count(), 0)

    def test_11(self):
        """Does not create outbox when payment creation fails."""

        from unittest.mock import patch

        with patch(
            'payments.views.PaymentOutbox.objects.create',
            side_effect=RuntimeError("Database error")
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    self.url,
                    {"order": self.order.id},
                    format='json'
                )

        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(PaymentOutbox.objects.count(), 0)

    def test_12(self):
        """Prevents duplicate Asaas checkout IDs across payments."""

        first_payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("99.90"),
            provider=Payment.Provider.ASAAS,
            provider_checkout_id="chk_unique_test123",
        )

        second_order = Order.objects.create(
            user=self.user,
            total_amount=Decimal("150.00"),
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Payment.objects.create(
                    order=second_order,
                    amount=Decimal("150.00"),
                    provider=Payment.Provider.ASAAS,
                    provider_checkout_id="chk_unique_test123",
                )

        self.assertEqual(
            Payment.objects.filter(
                provider_checkout_id="chk_unique_test123"
            ).count(),
            1,
        )