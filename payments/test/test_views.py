import uuid

from decimal import Decimal

from rest_framework import status
from rest_framework.test import APITestCase

from orders.models import Order
from payments.models import Payment, PaymentOutbox, PaymentReconciliation
from users.models import User
from django.db import IntegrityError, transaction
from django.utils import timezone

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

    def test_13(self):
        """Cannot create payment for order being processed."""

        self.order.status = Order.Status.PROCESSING
        self.order.save(update_fields=['status'])

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(PaymentOutbox.objects.count(), 0)

    def test_14(self):
        """Cannot create payment for shipped or delivered order."""

        for order_status in (
                Order.Status.SHIPPED,
                Order.Status.DELIVERED,
        ):
            with self.subTest(order_status=order_status):
                self.order.status = order_status
                self.order.save(update_fields=['status'])

                response = self.client.post(
                    self.url,
                    {"order": self.order.id},
                    format='json'
                )

                self.assertEqual(
                    response.status_code,
                    status.HTTP_400_BAD_REQUEST
                )

        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(PaymentOutbox.objects.count(), 0)

    def test_15(self):
        """Should retry failed checkout using the same payment and outbox."""

        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.FAILED,
            checkout_attempt_id=uuid.uuid4(),
        )

        outbox = PaymentOutbox.objects.create(
            payment=payment,
            status=PaymentOutbox.Status.PUBLISHED,
            available_at=timezone.now(),
            reservation_id=uuid.uuid4(),
            published_at=timezone.now(),
            last_error="Previous checkout failed",
        )

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_202_ACCEPTED,
        )

        payment.refresh_from_db()
        outbox.refresh_from_db()

        self.assertEqual(payment.id, response.data["id"])
        self.assertEqual(payment.checkout_status, Payment.CheckoutStatus.FAILED)

        self.assertEqual(outbox.status, PaymentOutbox.Status.PENDING)
        self.assertIsNone(outbox.reservation_id)
        self.assertIsNone(outbox.published_at)
        self.assertEqual(outbox.last_error, "")

        self.assertEqual(
            Payment.objects.filter(order=self.order).count(),
            1,
        )

        self.assertEqual(
            PaymentOutbox.objects.filter(payment=payment).count(),
            1,
        )

    def test_16(self):
        """Should not retry checkout with unknown result."""

        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.UNKNOWN,
        )

        outbox = PaymentOutbox.objects.create(
            payment=payment,
            status=PaymentOutbox.Status.PUBLISHED,
            available_at=timezone.now(),
        )

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_409_CONFLICT,
        )

        payment.refresh_from_db()
        outbox.refresh_from_db()

        self.assertEqual(
            payment.checkout_status,
            Payment.CheckoutStatus.UNKNOWN,
        )
        self.assertEqual(
            outbox.status,
            PaymentOutbox.Status.PUBLISHED,
        )
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)
        self.assertEqual(PaymentOutbox.objects.filter(payment=payment).count(), 1)

    def test_17(self):
        """Should not retry checkout that is already processing."""

        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.PROCESSING,
        )

        PaymentOutbox.objects.create(
            payment=payment,
            status=PaymentOutbox.Status.PUBLISHED,
            available_at=timezone.now(),
        )

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        payment.refresh_from_db()

        self.assertEqual(
            payment.checkout_status,
            Payment.CheckoutStatus.PROCESSING,
        )
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_18(self):
        """Should not retry an already created checkout."""

        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.CREATED,
            provider_checkout_id="chk_created_test18",
            provider_checkout_url="https://asaas.com/checkout/test18",
        )

        PaymentOutbox.objects.create(
            payment=payment,
            status=PaymentOutbox.Status.PUBLISHED,
            available_at=timezone.now(),
        )

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        payment.refresh_from_db()

        self.assertEqual(
            payment.checkout_status,
            Payment.CheckoutStatus.CREATED,
        )
        self.assertEqual(
            payment.provider_checkout_id,
            "chk_created_test18",
        )
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_19(self):
        """Should not retry checkout when reconciliation is pending."""

        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.FAILED,
        )

        outbox = PaymentOutbox.objects.create(
            payment=payment,
            status=PaymentOutbox.Status.PUBLISHED,
            available_at=timezone.now(),
        )

        PaymentReconciliation.objects.create(
            payment=payment,
            reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
            status=PaymentReconciliation.Status.PENDING,
            description="Requires manual reconciliation",
        )

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        outbox.refresh_from_db()

        self.assertEqual(outbox.status, PaymentOutbox.Status.PUBLISHED)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    def test_20(self):
        """Should not retry while outbox is being dispatched."""

        payment = Payment.objects.create(
            order=self.order,
            amount=self.order.total_amount,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.FAILED,
        )

        outbox = PaymentOutbox.objects.create(
            payment=payment,
            status=PaymentOutbox.Status.PROCESSING,
            available_at=timezone.now(),
            reservation_id=uuid.uuid4(),
        )

        response = self.client.post(
            self.url,
            {"order": self.order.id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        outbox.refresh_from_db()

        self.assertEqual(outbox.status, PaymentOutbox.Status.PROCESSING)
        self.assertIsNotNone(outbox.reservation_id)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

