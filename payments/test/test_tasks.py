import threading
import uuid

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import close_old_connections, DatabaseError
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from orders.models import Order
from payments.models import Payment, PaymentOutbox, PaymentReconciliation
from payments.service import (
    AsaasUnknownResultError,
    AsaasRequestRejectedError,
)
from payments.tasks import (
    create_asaas_checkout_task,
    dispatch_checkout_outbox,
)
from users.models import User

class CreateAsaasCheckoutTaskTest(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            first_name='Test',
            last_name='User',
            email='tasktest@email.com',
            password='password123'
        )

        self.order = Order.objects.create(
            user=self.user,
            total_amount=Decimal('100.00')
        )

        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal('100.00'),
            currency='BRL',
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.QUEUED
        )

    @patch('payments.tasks.create_asaas_checkout')
    def test_01(self, mock_create):
        """Successfully creates an Asaas checkout."""

        mock_create.return_value = {
            'checkout_id': 'checkout_123',
            'checkout_url': 'https://sandbox.asaas.com/checkout/123'
        }

        result = create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.CREATED
        )

        self.assertEqual(result['checkout_id'], 'checkout_123')
        self.assertEqual(
            result['checkout_url'],
            'https://sandbox.asaas.com/checkout/123'
        )

        mock_create.assert_called_once()

    @patch('payments.tasks.create_asaas_checkout')
    def test_02(self, mock_create):
        """Returns a message when payment does not exist."""

        result = create_asaas_checkout_task(999999)

        self.assertEqual(result, 'Payment does not exist')
        mock_create.assert_not_called()

    @patch('payments.tasks.create_asaas_checkout')
    def test_03(self, mock_create):
        """Does not create checkout when it is already created."""

        self.payment.checkout_status = Payment.CheckoutStatus.CREATED
        self.payment.save()

        result = create_asaas_checkout_task(self.payment.id)

        self.assertEqual(result, 'Checkout already created')
        mock_create.assert_not_called()

    @patch('payments.tasks.create_asaas_checkout')
    def test_04(self, mock_create):
        """Does not create checkout when it is already processing."""

        self.payment.checkout_status = Payment.CheckoutStatus.PROCESSING
        self.payment.checkout_locked_until = timezone.now() + timedelta(minutes=2)
        self.payment.save()

        result = create_asaas_checkout_task(self.payment.id)

        self.assertEqual(result, 'Checkout already processing')
        mock_create.assert_not_called()

    @patch('payments.tasks.create_asaas_checkout')
    def test_05(self, mock_create):
        """Does not create checkout when payment is not pending."""

        self.payment.status = Payment.Status.CANCELED
        self.payment.save()

        result = create_asaas_checkout_task(self.payment.id)

        self.assertEqual(result, 'Payment is no longer pending')
        mock_create.assert_not_called()

    @patch('payments.tasks.create_asaas_checkout')
    def test_06(self, mock_create):
        """Sets checkout status to UNKNOWN when result is uncertain."""

        mock_create.side_effect = AsaasUnknownResultError(
            'Unknown checkout result'
        )

        result = create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.UNKNOWN
        )

        self.assertEqual(
            result,
            'Checkout creation result is unknown'
        )

    @patch('payments.tasks.create_asaas_checkout')
    def test_07(self, mock_create):
        """Sets checkout status to FAILED when Asaas rejects the request."""

        mock_create.side_effect = AsaasRequestRejectedError(
            'Request rejected'
        )

        result = create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.FAILED
        )

        self.assertEqual(result, 'Checkout creation failed')

    @patch('payments.tasks.create_asaas_checkout')
    def test_08(self, mock_create):
        """Sets checkout status to UNKNOWN and propagates unexpected errors."""

        mock_create.side_effect = RuntimeError(
            'Unexpected error'
        )

        with self.assertRaises(RuntimeError):
            create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.UNKNOWN
        )

    @patch('payments.tasks.create_asaas_checkout')
    def test_09(self, mock_create):
        """Does not persist checkout when payment is canceled during request."""

        def create_checkout(payment):
            Payment.objects.filter(pk=payment.id).update(
                status=Payment.Status.CANCELED
            )

            return {
                'checkout_id': 'checkout_123',
                'checkout_url': 'https://sandbox.asaas.com/checkout/123'
            }

        mock_create.side_effect = create_checkout

        result = create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.status,
            Payment.Status.CANCELED
        )

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.PROCESSING
        )

        self.assertEqual(self.payment.provider_checkout_id, '')
        self.assertEqual(self.payment.provider_checkout_url, '')

        self.assertEqual(
            result,
            'Checkout attempt is no longer valid'
        )

    @patch('payments.tasks.create_asaas_checkout')
    def test_10(self, mock_create):
        """Sets checkout status to UNKNOWN when result persistence fails."""

        mock_create.return_value = {
            'checkout_id': 'checkout_123',
            'checkout_url': 'https://sandbox.asaas.com/checkout/123'
        }

        original_save = Payment.save

        def save_with_failure(instance, *args, **kwargs):
            if instance.checkout_status == Payment.CheckoutStatus.CREATED:
                raise DatabaseError('Database unavailable')

            return original_save(instance, *args, **kwargs)

        with patch.object(
                Payment,
                'save',
                autospec=True,
                side_effect=save_with_failure
        ):
            with self.assertRaises(DatabaseError):
                create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.UNKNOWN
        )

    @patch('payments.tasks.create_asaas_checkout')
    def test_11(self, mock_create):
        """Persists checkout when lease expires during Asaas request."""

        def create_checkout_with_expired_lease(payment):
            Payment.objects.filter(id=payment.id).update(
                checkout_status=Payment.CheckoutStatus.UNKNOWN,
                checkout_locked_until=None,
            )

            return {
                'checkout_id': 'checkout_123',
                'checkout_url': 'https://sandbox.asaas.com/checkout/123',
            }

        mock_create.side_effect = create_checkout_with_expired_lease

        result = create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(result['checkout_id'], 'checkout_123')
        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.CREATED,
        )
        self.assertEqual(self.payment.provider, Payment.Provider.ASAAS)
        self.assertEqual(self.payment.provider_checkout_id, 'checkout_123')
        self.assertEqual(
            self.payment.provider_checkout_url,
            'https://sandbox.asaas.com/checkout/123',
        )
        self.assertIsNone(self.payment.checkout_locked_until)

    def test_12(self):
        """Expired processing lease creates unknown checkout reconciliation."""
        self.payment.checkout_status = Payment.CheckoutStatus.PROCESSING
        self.payment.checkout_locked_until = timezone.now() - timedelta(minutes=1)
        self.payment.save(update_fields=[
            "checkout_status",
            "checkout_locked_until",
        ])

        create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.UNKNOWN,
        )

        reconciliation = PaymentReconciliation.objects.get(
            payment=self.payment,
            reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
            status=PaymentReconciliation.Status.PENDING,
        )

        self.assertIsNotNone(reconciliation)

    def test_13(self):
        """Unknown Asaas result creates reconciliation."""
        with patch(
                "payments.tasks.create_asaas_checkout",
                side_effect=AsaasUnknownResultError("Unknown result"),
        ):
            create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.UNKNOWN,
        )

        self.assertTrue(
            PaymentReconciliation.objects.filter(
                payment=self.payment,
                reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
                status=PaymentReconciliation.Status.PENDING,
            ).exists()
        )

    def test_14(self):
        """Unexpected error creates reconciliation and is re-raised."""
        with patch(
                "payments.tasks.create_asaas_checkout",
                side_effect=RuntimeError("Unexpected error"),
        ):
            with self.assertRaises(RuntimeError):
                create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.UNKNOWN,
        )

        self.assertTrue(
            PaymentReconciliation.objects.filter(
                payment=self.payment,
                reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
                status=PaymentReconciliation.Status.PENDING,
            ).exists()
        )

    def test_15(self):
        """Existing pending reconciliation is not duplicated."""
        self.payment.checkout_status = Payment.CheckoutStatus.UNKNOWN
        self.payment.checkout_locked_until = None
        self.payment.save(update_fields=[
            "checkout_status",
            "checkout_locked_until",
        ])

        PaymentReconciliation.objects.create(
            payment=self.payment,
            reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
            status=PaymentReconciliation.Status.PENDING,
            description="Existing pending reconciliation.",
        )

        with patch("payments.tasks.create_asaas_checkout") as mock_create:
            create_asaas_checkout_task(self.payment.id)

        mock_create.assert_not_called()

        self.assertEqual(
            PaymentReconciliation.objects.filter(
                payment=self.payment,
                reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
                status=PaymentReconciliation.Status.PENDING,
            ).count(),
            1,
        )

    def test_16(self):
        """Late successful result automatically resolves reconciliation."""
        reconciliation = PaymentReconciliation.objects.create(
            payment=self.payment,
            reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
            status=PaymentReconciliation.Status.PENDING,
            description="Checkout result was previously unknown.",
        )

        def create_checkout_after_lease_expiration(payment):
            Payment.objects.filter(pk=payment.pk).update(
                checkout_status=Payment.CheckoutStatus.UNKNOWN,
                checkout_locked_until=None,
            )

            return {
                "checkout_id": "checkout_late_success",
                "checkout_url": "https://asaas.com/checkout/late-success",
            }

        with patch(
                "payments.tasks.create_asaas_checkout",
                side_effect=create_checkout_after_lease_expiration,
        ):
            create_asaas_checkout_task(self.payment.id)

        self.payment.refresh_from_db()
        reconciliation.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.CREATED,
        )

        self.assertEqual(
            self.payment.provider_checkout_id,
            "checkout_late_success",
        )

        self.assertEqual(
            reconciliation.status,
            PaymentReconciliation.Status.RESOLVED,
        )

        self.assertIsNotNone(reconciliation.resolved_at)
        self.assertIn("Automatically resolved", reconciliation.resolution_notes)

class DispatchCheckoutOutboxTest(TestCase):

    def setUp(self):
        self.user = User.objects.create_user(
            first_name='Test',
            last_name='User',
            email='outbox@email.com',
            password='password123'
        )

        self.order = Order.objects.create(
            user=self.user,
            total_amount=Decimal('100.00')
        )

        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal('100.00'),
            currency='BRL',
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.QUEUED
        )

        self.outbox_event = PaymentOutbox.objects.create(
            payment=self.payment,
            status=PaymentOutbox.Status.PENDING,
            available_at=timezone.now()
        )

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_01(self, mock_delay):
        """Returns zero when there are no available outbox events."""

        self.outbox_event.available_at = timezone.now() + timedelta(minutes=5)
        self.outbox_event.save()

        result = dispatch_checkout_outbox()

        self.assertEqual(result, 0)
        mock_delay.assert_not_called()

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_02(self, mock_delay):
        """Publishes an available pending outbox event."""

        result = dispatch_checkout_outbox()

        self.outbox_event.refresh_from_db()

        self.assertEqual(result, 1)

        self.assertEqual(
            self.outbox_event.status,
            PaymentOutbox.Status.PUBLISHED
        )

        self.assertEqual(self.outbox_event.attempts, 1)
        self.assertIsNotNone(self.outbox_event.reservation_id)
        self.assertIsNotNone(self.outbox_event.published_at)
        self.assertEqual(self.outbox_event.last_error, '')

        mock_delay.assert_called_once_with(self.payment.id)

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_03(self, mock_delay):
        """Publishes multiple available outbox events."""

        order_2 = Order.objects.create(
            user=self.user,
            total_amount=Decimal('50.00')
        )

        payment_2 = Payment.objects.create(
            order=order_2,
            amount=Decimal('50.00'),
            currency='BRL',
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.QUEUED
        )

        outbox_event_2 = PaymentOutbox.objects.create(
            payment=payment_2,
            status=PaymentOutbox.Status.PENDING,
            available_at=timezone.now()
        )

        result = dispatch_checkout_outbox()

        self.outbox_event.refresh_from_db()
        outbox_event_2.refresh_from_db()

        self.assertEqual(result, 2)

        self.assertEqual(
            self.outbox_event.status,
            PaymentOutbox.Status.PUBLISHED
        )

        self.assertEqual(
            outbox_event_2.status,
            PaymentOutbox.Status.PUBLISHED
        )

        self.assertNotEqual(
            self.outbox_event.reservation_id,
            outbox_event_2.reservation_id
        )

        self.assertEqual(mock_delay.call_count, 2)

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_04(self, mock_delay):
        """Reprocesses an outbox event with an expired lease."""

        self.outbox_event.status = PaymentOutbox.Status.PROCESSING
        self.outbox_event.available_at = timezone.now() - timedelta(minutes=3)
        self.outbox_event.reservation_id = uuid.uuid4()
        self.outbox_event.save()

        previous_reservation_id = self.outbox_event.reservation_id

        result = dispatch_checkout_outbox()

        self.outbox_event.refresh_from_db()

        self.assertEqual(result, 1)

        self.assertEqual(
            self.outbox_event.status,
            PaymentOutbox.Status.PUBLISHED
        )

        self.assertEqual(self.outbox_event.attempts, 1)

        self.assertNotEqual(
            self.outbox_event.reservation_id,
            previous_reservation_id
        )

        mock_delay.assert_called_once_with(self.payment.id)

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_05(self, mock_delay):
        """Does not process an outbox event with a valid lease."""

        self.outbox_event.status = PaymentOutbox.Status.PROCESSING
        self.outbox_event.available_at = timezone.now() + timedelta(minutes=2)
        self.outbox_event.reservation_id = uuid.uuid4()
        self.outbox_event.save()

        previous_reservation_id = self.outbox_event.reservation_id

        result = dispatch_checkout_outbox()

        self.outbox_event.refresh_from_db()

        self.assertEqual(result, 0)

        self.assertEqual(
            self.outbox_event.status,
            PaymentOutbox.Status.PROCESSING
        )

        self.assertEqual(
            self.outbox_event.reservation_id,
            previous_reservation_id
        )

        self.assertEqual(self.outbox_event.attempts, 0)

        mock_delay.assert_not_called()

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_06(self, mock_delay):
        """Keeps the event processing when Celery publication fails."""

        mock_delay.side_effect = Exception('Redis unavailable')

        result = dispatch_checkout_outbox()

        self.outbox_event.refresh_from_db()

        self.assertEqual(result, 0)

        self.assertEqual(
            self.outbox_event.status,
            PaymentOutbox.Status.PROCESSING
        )

        self.assertEqual(self.outbox_event.attempts, 1)
        self.assertIsNotNone(self.outbox_event.reservation_id)
        self.assertIsNone(self.outbox_event.published_at)

        self.assertEqual(
            self.outbox_event.last_error,
            'Redis unavailable'
        )

        mock_delay.assert_called_once_with(self.payment.id)

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_07(self, mock_delay):
        """Does not publish an event after losing its reservation."""

        new_reservation_id = uuid.uuid4()

        def change_reservation(payment_id):
            PaymentOutbox.objects.filter(
                id=self.outbox_event.id
            ).update(
                reservation_id=new_reservation_id
            )

        mock_delay.side_effect = change_reservation

        result = dispatch_checkout_outbox()

        self.outbox_event.refresh_from_db()

        self.assertEqual(result, 0)

        self.assertEqual(
            self.outbox_event.status,
            PaymentOutbox.Status.PROCESSING
        )

        self.assertEqual(
            self.outbox_event.reservation_id,
            new_reservation_id
        )

        self.assertIsNone(self.outbox_event.published_at)

        mock_delay.assert_called_once_with(self.payment.id)

class DispatchCheckoutOutboxConcurrencyTest(TransactionTestCase):

    reset_sequences = True

    def setUp(self):
        self.user = User.objects.create_user(
            first_name='Test',
            last_name='User',
            email='concurrency@email.com',
            password='password123'
        )

        self.order = Order.objects.create(
            user=self.user,
            total_amount=Decimal('100.00')
        )

        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal('100.00'),
            currency='BRL',
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.QUEUED
        )

        self.outbox_event = PaymentOutbox.objects.create(
            payment=self.payment,
            status=PaymentOutbox.Status.PENDING,
            available_at=timezone.now()
        )

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_01(self, mock_delay):
        """Only one dispatcher publishes the same outbox event."""

        barrier = threading.Barrier(2)
        results = []
        errors = []

        def run_dispatcher():
            close_old_connections()

            try:
                barrier.wait()
                result = dispatch_checkout_outbox()
                results.append(result)
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        threads = [
            threading.Thread(target=run_dispatcher),
            threading.Thread(target=run_dispatcher),
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.outbox_event.refresh_from_db()

        self.assertEqual(sum(results), 1)
        self.assertEqual(self.outbox_event.status, PaymentOutbox.Status.PUBLISHED)
        self.assertEqual(self.outbox_event.attempts, 1)
        self.assertEqual(mock_delay.call_count, 1)

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_02(self, mock_delay):
        """A dispatcher does not process an event locked by another transaction."""

        barrier = threading.Barrier(2)
        results = []
        errors = []

        def hold_lock():
            close_old_connections()

            try:
                with transaction.atomic():
                    PaymentOutbox.objects.select_for_update().get(
                        id=self.outbox_event.id
                    )

                    barrier.wait()
                    time.sleep(1)
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        def run_dispatcher():
            close_old_connections()

            try:
                barrier.wait()
                results.append(dispatch_checkout_outbox())
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        import time
        from django.db import transaction

        threads = [
            threading.Thread(target=hold_lock),
            threading.Thread(target=run_dispatcher),
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.outbox_event.refresh_from_db()

        self.assertEqual(results, [0])
        self.assertEqual(self.outbox_event.status, PaymentOutbox.Status.PENDING)
        mock_delay.assert_not_called()

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_03(self, mock_delay):
        """Concurrent dispatchers do not reserve an event twice."""

        barrier = threading.Barrier(2)
        results = []
        errors = []

        def run_dispatcher():
            close_old_connections()

            try:
                barrier.wait()
                results.append(dispatch_checkout_outbox())
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()

        threads = [
            threading.Thread(target=run_dispatcher),
            threading.Thread(target=run_dispatcher),
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertEqual(errors, [])
        self.outbox_event.refresh_from_db()

        self.assertEqual(self.outbox_event.attempts, 1)
        self.assertIsNotNone(self.outbox_event.reservation_id)
        self.assertEqual(mock_delay.call_count, 1)

    @patch('payments.tasks.create_asaas_checkout_task.delay')
    def test_04(self, mock_delay):
        """Concurrent dispatchers process different events independently."""

        order_2 = Order.objects.create(
            user=self.user,
            total_amount=Decimal('50.00')
        )

        payment_2 = Payment.objects.create(
            order=order_2,
            amount=Decimal('50.00'),
            currency='BRL',
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            checkout_status=Payment.CheckoutStatus.QUEUED
        )

        outbox_event_2 = PaymentOutbox.objects.create(
            payment=payment_2,
            status=PaymentOutbox.Status.PENDING,
            available_at=timezone.now()
        )

        result = dispatch_checkout_outbox()

        self.outbox_event.refresh_from_db()
        outbox_event_2.refresh_from_db()

        self.assertEqual(result, 2)
        self.assertEqual(self.outbox_event.status, PaymentOutbox.Status.PUBLISHED)
        self.assertEqual(outbox_event_2.status, PaymentOutbox.Status.PUBLISHED)
        self.assertEqual(self.outbox_event.attempts, 1)
        self.assertEqual(outbox_event_2.attempts, 1)
        self.assertEqual(mock_delay.call_count, 2)