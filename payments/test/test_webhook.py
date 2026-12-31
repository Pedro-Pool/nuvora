import json
import threading
import uuid

from django.db import close_old_connections
from stores.models import Store
from django.test import override_settings, TestCase, TransactionTestCase
from rest_framework import status
from rest_framework.test import APIClient
from decimal import Decimal
from unittest.mock import patch
from django.utils import timezone

from orders.models import Order, OrderItem
from payments.models import Payment, AsaasWebhookEvent, PaymentReconciliation
from products.models import Product
from users.models import User


@override_settings(ASAAS_WEBHOOK_TOKEN='test_webhook_token')
class AsaasWebhookTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = "/api/payments/webhook/asaas/"

        self.user = User.objects.create_user(
            first_name="Test",
            last_name="User",
            email="usertest@email.com",
            password="password123"
        )

        self.store = Store.objects.create(
            owner=self.user,
            name="Test Store",
        )

        self.product = Product.objects.create(
            store=self.store,
            name="Test Product",
            price=Decimal("90.00"),
            stock=10,
        )

        self.order = Order.objects.create(
            user=self.user,
            total_amount=Decimal("90.00"),
            status=Order.Status.PENDING,
        )

        self.order_item = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_name=self.product.name,
            unit_price=Decimal("90.00"),
            quantity=1,
        )

        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("90.00"),
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            provider_checkout_id="chk_test123"
        )

        self.payload = {
            "id":"evt_test123",
            "event":"CHECKOUT_PAID",
            "checkout":{
                "id":"chk_test123",
                "status":"PAID",
                "externalReference":str(self.payment.reference),
                "items":[{
                    "name":"Test Product",
                    "quantity":1,
                    "value":90.00
                }]
            },
        }

        self.headers = {
            "HTTP_ASAAS_ACCESS_TOKEN":"test_webhook_token",
        }

        self.asaas_payment_data = {
            "id": "pay_test123",
            "checkoutSession": "chk_test123",
            "value": 90.00,
            "status": "CONFIRMED",
        }

        patcher = patch(
            "payments.views.get_asaas_payment_by_checkout_session",
            return_value=self.asaas_payment_data,
        )

        self.mock_get_asaas_payment = patcher.start()
        self.addCleanup(patcher.stop)

    def create_second_payment(self):
        second_order = Order.objects.create(
            user=self.user,
            total_amount=Decimal("90.00"),
            status=Order.Status.PENDING,
        )

        OrderItem.objects.create(
            order=second_order,
            product=self.product,
            product_name=self.product.name,
            unit_price=Decimal("90.00"),
            quantity=1,
        )

        second_payment = Payment.objects.create(
            order=second_order,
            amount=Decimal("90.00"),
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            provider_checkout_id="chk_second123",
        )

        return second_order, second_payment

    def test_01(self):
        """Webhook approves payment and confirms orders"""

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.APPROVED)
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)
        self.assertEqual(
            self.payment.provider_payment_id,
            "pay_test123",
        )

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

    def test_02(self):
        """Duplicate webhook is not processed twice"""

        first_response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )
        second_response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        event = AsaasWebhookEvent.objects.get(
            event_id="evt_test123"
        )

        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.status_code, status.HTTP_200_OK)

        self.assertEqual(AsaasWebhookEvent.objects.filter(event_id="evt_test123").count(), 1)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.APPROVED)
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)

    def test_03(self):
        """Webhook reject request with an invalid token"""

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            HTTP_ASAAS_ACCESS_TOKEN="invalid_token",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self.assertFalse(AsaasWebhookEvent.objects.filter(event_id="evt_test123").exists())

    def test_04(self):
        """Late payment for a canceled order creates a reconciliation."""

        self.order.status = Order.Status.CANCELED
        self.order.save(update_fields=["status"])

        self.payment.status = Payment.Status.CANCELED
        self.payment.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.CANCELED)
        self.assertEqual(self.order.status, Order.Status.CANCELED)
        self.assertEqual(
            self.payment.provider_payment_id,
            "pay_test123",
        )

        reconciliation = PaymentReconciliation.objects.get(
            payment=self.payment,
            reason=PaymentReconciliation.Reason.LATE_PAYMENT,
        )

        self.assertIn("pay_test123", reconciliation.description)
        self.assertIn("canceled", reconciliation.description.lower())
        self.assertTrue(reconciliation.created_at)
        self.assertEqual(reconciliation.resolution_notes, "")
        self.assertIsNone(reconciliation.resolved_at)

        self.assertEqual(
            reconciliation.status,
            PaymentReconciliation.Status.PENDING,
        )

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_05(self):
        """Webhook confirms checkout creation without approving payment."""

        self.payment.provider_checkout_id = ""
        self.payment.save(update_fields=["provider_checkout_id"])

        payload = {
            **self.payload,
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "status": "ACTIVE",
                "link": "https://sandbox.asaas.com/checkout/test123",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(
            self.payment.provider_checkout_id,
            "chk_test123"
        )
        self.assertEqual(
            self.payment.provider_checkout_url,
            "https://sandbox.asaas.com/checkout/test123"
        )
        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.CREATED
        )

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

    def test_06(self):
        """Webhook does not approve a checkout with different status"""

        payload = {
            **self.payload,
            "checkout":{
                **self.payload['checkout'],
                "status":"PENDING",
            }
        }
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertFalse(AsaasWebhookEvent.objects.filter(event_id="evt_test123").exists())

    def test_07(self):
        """Webhook reject a checkout that does not exist locally"""

        payload = {
            **self.payload,
            "checkout":{
                **self.payload['checkout'],
                "id":"chk_nonexist",
            }
        }
        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertFalse(AsaasWebhookEvent.objects.filter(event_id="evt_test123").exists())

    def test_08(self):
        """Different events for the same checkout do not duplicate approval"""

        second_payload = {
            **self.payload,
            "id":"evt_test456"
        }

        first_response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )
        second_response = self.client.post(
            self.url,
            data=json.dumps(second_payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.APPROVED)
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)

        self.assertEqual(AsaasWebhookEvent.objects.filter(processed=True).count(), 2)

    def test_09(self):
        """Webhook rejects invalid JSON"""

        response = self.client.post(
            self.url,
            data='{"id": invalid json}',
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST
        )

        self.assertEqual(
            response.data["detail"],
            "Invalid JSON"
        )

        self.assertEqual(
            AsaasWebhookEvent.objects.count(),
            0
        )

    def test_10(self):
        """Webhook rejects JSON that is not an object"""

        response = self.client.post(
            self.url,
            data=json.dumps(["invalid", "payload"]),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST
        )

        self.assertEqual(
            response.data["detail"],
            "JSON body must be an object"
        )

        self.assertEqual(
            AsaasWebhookEvent.objects.count(),
            0
        )

    def test_11(self):
        """Webhook rejects payload without event ID"""

        payload = {
            "event": "CHECKOUT_PAID",
            "checkout": {
                "id": "chk_test123",
                "status": "PAID",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST
        )

        self.assertEqual(
            response.data["detail"],
            "Missing or invalid event ID"
        )

        self.assertEqual(
            AsaasWebhookEvent.objects.count(),
            0
        )

    def test_12(self):
        """Webhook rejects payload without event type"""

        payload = {
            "id": "evt_test_missing_type",
            "checkout": {
                "id": "chk_test123",
                "status": "PAID",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST
        )

        self.assertEqual(
            response.data["detail"],
            "Missing or invalid event type"
        )

        self.assertEqual(
            AsaasWebhookEvent.objects.count(),
            0
        )

    @override_settings(ASAAS_WEBHOOK_TOKEN="")
    def test_13(self):
        """Webhook rejects request when token is not configured"""

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data["detail"], "Invalid webhook token")
        self.assertEqual(AsaasWebhookEvent.objects.count(), 0)

    def test_14(self):
        """Webhook rejects checkout without ID"""

        payload = {
            "id": "evt_missing_checkout_id",
            "event": "CHECKOUT_PAID",
            "checkout": {
                "status": "PAID",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "Missing or invalid checkout ID")
        self.assertEqual(AsaasWebhookEvent.objects.count(), 0)

    def test_15(self):
        """Webhook rejects invalid checkout object"""

        payload = {
            "id": "evt_invalid_checkout",
            "event": "CHECKOUT_PAID",
            "checkout": "invalid",
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "Missing or invalid checkout object")
        self.assertEqual(AsaasWebhookEvent.objects.count(), 0)

    def test_16(self):
        """Webhook creates reconciliation for a failed payment."""

        self.payment.status = Payment.Status.FAILED
        self.payment.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.payment.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.assertEqual(
            self.payment.provider_payment_id,
            "pay_test123",
        )

        reconciliation = PaymentReconciliation.objects.get(
            payment=self.payment,
            reason=PaymentReconciliation.Reason.LATE_PAYMENT,
            status=PaymentReconciliation.Status.PENDING,
        )

        self.assertIn("pay_test123", reconciliation.description)

        event = AsaasWebhookEvent.objects.get()
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

    def test_17(self):
        """Webhook rejects empty event ID"""

        payload = {
            "id": "   ",
            "event": "CHECKOUT_PAID",
            "checkout": {
                "id": "chk_test123",
                "status": "PAID",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "Missing or invalid event ID")
        self.assertEqual(AsaasWebhookEvent.objects.count(), 0)

    def test_18(self):
        """Webhook rejects invalid event type"""

        payload = {
            "id": "evt_invalid_type",
            "event": 123,
            "checkout": {
                "id": "chk_test123",
                "status": "PAID",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "Missing or invalid event type")
        self.assertEqual(AsaasWebhookEvent.objects.count(), 0)

    def test_19(self):
        """Webhook rejects checkout ID with invalid type"""

        payload = {
            "id": "evt_invalid_checkout_id",
            "event": "CHECKOUT_PAID",
            "checkout": {
                "id": 12345,
                "status": "PAID",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "Missing or invalid checkout ID")
        self.assertEqual(AsaasWebhookEvent.objects.count(), 0)

    def test_20(self):
        """Webhook rejects reused event ID with different event type"""

        AsaasWebhookEvent.objects.create(
            event_id="evt_test123",
            event_type="PAYMENT_CREATED",
            processed=False,
        )

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data["detail"], "Event detail mismatch")

        self.payment.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertFalse(event.processed)

    def test_21(self):
        """Webhook rejects payment approval for an order in processing"""

        self.order.status = Order.Status.PROCESSING
        self.order.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        self.assertEqual(
            response.data["detail"],
            "Order is not eligible for payment approval"
        )

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PROCESSING)

        event = AsaasWebhookEvent.objects.get()
        self.assertFalse(event.processed)

    def test_22(self):
        """Webhook rejects payment approval for an order in shipped status"""

        self.order.status = Order.Status.SHIPPED
        self.order.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        self.assertEqual(
            response.data["detail"],
            "Order is not eligible for payment approval"
        )

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.SHIPPED)

        event = AsaasWebhookEvent.objects.get()
        self.assertFalse(event.processed)

    def test_23(self):
        """Webhook rejects payment approval for an order in delivered status"""

        self.order.status = Order.Status.DELIVERED
        self.order.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        self.assertEqual(
            response.data["detail"],
            "Order is not eligible for payment approval"
        )

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.DELIVERED)

        event = AsaasWebhookEvent.objects.get()
        self.assertFalse(event.processed)

    def test_24(self):
        """Webhook rejects missing checkout external reference"""

        self.payload["checkout"].pop("externalReference")

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertEqual(
            response.data["detail"],
            "Missing or invalid checkout external reference"
        )

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        self.assertFalse(
            AsaasWebhookEvent.objects.filter(event_id="evt_test123").exists()
        )

    def test_25(self):
        """Webhook rejects mismatched checkout external reference"""

        self.payload["checkout"]["externalReference"] = str(uuid.uuid4())

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertEqual(
            response.data["detail"],
            "Checkout external reference mismatch"
        )

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        self.assertFalse(
            AsaasWebhookEvent.objects.filter(event_id="evt_test123").exists()
        )

    def test_26(self):
        """Webhook rejects checkout with a different product name"""

        self.payload["checkout"]["items"][0]["name"] = "Different Product"

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers,
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["detail"],
            "Checkout items do not match order items",
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertFalse(event.processed)

    def test_27(self):
        """Webhook rejects checkout with a different product price"""

        self.payload["checkout"]["items"][0]["value"] = 80.00

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers,
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["detail"],
            "Checkout items do not match order items",
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertFalse(event.processed)

    def test_28(self):
        """Webhook rejects checkout with a different product quantity"""

        self.payload["checkout"]["items"][0]["quantity"] = 2

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers,
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["detail"],
            "Checkout items do not match order items",
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertFalse(event.processed)

    def test_29(self):
        """Webhook rejects duplicated checkout items"""

        self.payload["checkout"]["items"] = [
            {
                "name": "Test Product",
                "quantity": 1,
                "value": 45.00,
            },
            {
                "name": "Test Product",
                "quantity": 1,
                "value": 45.00,
            },
        ]

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers,
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.data["detail"],
            "Checkout items do not match order items",
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertFalse(event.processed)

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_30(self):
        """Webhook rejects checkout link without HTTPS."""

        payload = {
            **self.payload,
            "id": "evt_invalid_http",
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "status": "ACTIVE",
                "link": "http://sandbox.asaas.com/checkout/test123",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.checkout_status, Payment.CheckoutStatus.QUEUED)
        self.assertFalse(
            AsaasWebhookEvent.objects.get(event_id="evt_invalid_http").processed
        )

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_31(self):
        """Webhook rejects checkout link with an unauthorized host."""

        payload = {
            **self.payload,
            "id": "evt_invalid_host",
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "status": "ACTIVE",
                "link": "https://malicious.example.com/checkout/test123",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.checkout_status, Payment.CheckoutStatus.QUEUED)
        self.assertFalse(
            AsaasWebhookEvent.objects.get(event_id="evt_invalid_host").processed
        )

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_32(self):
        """Webhook rejects checkout link containing credentials."""

        payload = {
            **self.payload,
            "id": "evt_invalid_credentials",
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "status": "ACTIVE",
                "link": "https://user:password@sandbox.asaas.com/checkout/test123",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.checkout_status, Payment.CheckoutStatus.QUEUED)
        self.assertFalse(
            AsaasWebhookEvent.objects.get(event_id="evt_invalid_credentials").processed
        )

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_33(self):
        """Webhook rejects a different checkout ID for an existing payment."""

        payload = {
            **self.payload,
            "id": "evt_checkout_id_conflict",
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "id": "chk_different123",
                "status": "ACTIVE",
                "link": "https://sandbox.asaas.com/checkout/different123",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.provider_checkout_id,
            "chk_test123"
        )
        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.QUEUED
        )

        event = AsaasWebhookEvent.objects.get(
            event_id="evt_checkout_id_conflict"
        )
        self.assertFalse(event.processed)
        self.assertIsNone(event.processed_at)

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_34(self):
        """Duplicate CHECKOUT_CREATED event is not processed twice."""

        payload = {
            **self.payload,
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "status": "ACTIVE",
                "link": "https://sandbox.asaas.com/checkout/test123",
            },
        }

        first_response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        second_response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.CREATED
        )
        self.assertEqual(self.payment.provider_checkout_id, "chk_test123")

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

        self.assertEqual(
            AsaasWebhookEvent.objects.filter(event_id="evt_test123").count(),
            1
        )

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_35(self):
        """Rejects a different checkout URL for an existing checkout ID."""

        self.payment.provider_checkout_url = (
            "https://sandbox.asaas.com/checkout/original"
        )
        self.payment.save(update_fields=["provider_checkout_url"])

        payload = {
            **self.payload,
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "status": "ACTIVE",
                "link": "https://sandbox.asaas.com/checkout/different",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_409_CONFLICT
        )

        self.payment.refresh_from_db()

        self.assertEqual(
            self.payment.provider_checkout_id,
            "chk_test123"
        )
        self.assertEqual(
            self.payment.provider_checkout_url,
            "https://sandbox.asaas.com/checkout/original"
        )
        self.assertEqual(
            self.payment.checkout_status,
            Payment.CheckoutStatus.QUEUED
        )

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertFalse(event.processed)
        self.assertIsNone(event.processed_at)

    def test_36(self):
        """Webhook rejects a different Asaas payment ID."""

        self.payment.provider_payment_id = "pay_different123"
        self.payment.save(update_fields=["provider_payment_id"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_409_CONFLICT,
        )

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(
            self.payment.provider_payment_id,
            "pay_different123",
        )
        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertFalse(event.processed)

    def test_37(self):
        """Webhook rejects event associated with another payment."""

        second_order, second_payment = self.create_second_payment()

        AsaasWebhookEvent.objects.create(
            event_id="evt_test123",
            event_type="CHECKOUT_PAID",
            payment=self.payment,
        )

        payload = {
            **self.payload,
            "checkout": {
                **self.payload["checkout"],
                "id": "chk_second123",
                "externalReference": str(second_payment.reference),
            },
        }

        self.mock_get_asaas_payment.return_value = {
            "id": "pay_second123",
            "checkoutSession": "chk_second123",
            "value": 90.00,
            "status": "CONFIRMED",
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        second_payment.refresh_from_db()
        second_order.refresh_from_db()

        self.assertEqual(second_payment.status, Payment.Status.PENDING)
        self.assertEqual(second_order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")

        self.assertEqual(event.payment_id, self.payment.pk)
        self.assertFalse(event.processed)

    def test_38(self):
        """Webhook rejects another payment even when event was processed."""

        second_order, second_payment = self.create_second_payment()

        AsaasWebhookEvent.objects.create(
            event_id="evt_test123",
            event_type="CHECKOUT_PAID",
            payment=self.payment,
            processed=True,
            processed_at=timezone.now(),
        )

        payload = {
            **self.payload,
            "checkout": {
                **self.payload["checkout"],
                "id": "chk_second123",
                "externalReference": str(second_payment.reference),
            },
        }

        self.mock_get_asaas_payment.return_value = {
            "id": "pay_second123",
            "checkoutSession": "chk_second123",
            "value": 90.00,
            "status": "CONFIRMED",
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)

        second_payment.refresh_from_db()
        second_order.refresh_from_db()

        self.assertEqual(second_payment.status, Payment.Status.PENDING)
        self.assertEqual(second_order.status, Order.Status.PENDING)

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")

        self.assertEqual(event.payment_id, self.payment.pk)
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

    def test_39(self):
        """Webhook preserves idempotency for the same payment."""

        event = AsaasWebhookEvent.objects.create(
            event_id="evt_test123",
            event_type="CHECKOUT_PAID",
            payment=self.payment,
            processed=True,
            processed_at=timezone.now(),
        )

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        event.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertEqual(event.payment_id, self.payment.pk)
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

        self.mock_get_asaas_payment.assert_not_called()

    def test_40(self):
        """Webhook associates legacy event without payment."""

        event = AsaasWebhookEvent.objects.create(
            event_id="evt_test123",
            event_type="CHECKOUT_PAID",
            payment=None,
        )

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        event.refresh_from_db()

        self.assertEqual(event.payment_id, self.payment.pk)
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

        self.assertEqual(self.payment.status, Payment.Status.APPROVED)
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)

    def test_41(self):
        """Webhook associates legacy processed event with payment."""

        event = AsaasWebhookEvent.objects.create(
            event_id="evt_test123",
            event_type="CHECKOUT_PAID",
            payment=None,
            processed=True,
            processed_at=timezone.now(),
        )

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        event.refresh_from_db()

        self.assertEqual(event.payment_id, self.payment.pk)
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.status, Order.Status.PENDING)

        self.mock_get_asaas_payment.assert_called_once_with("chk_test123")

    @override_settings(ASAAS_CHECKOUT_HOST="sandbox.asaas.com")
    def test_42(self):
        """Webhook rejects event type mismatch for another payment."""

        second_order, second_payment = self.create_second_payment()

        event = AsaasWebhookEvent.objects.create(
            event_id="evt_test123",
            event_type="CHECKOUT_PAID",
            payment=self.payment,
        )

        payload = {
            **self.payload,
            "event": "CHECKOUT_CREATED",
            "checkout": {
                **self.payload["checkout"],
                "id": "chk_second123",
                "status": "ACTIVE",
                "externalReference": str(second_payment.reference),
                "link": "https://sandbox.asaas.com/checkout/second123",
            },
        }

        response = self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        second_payment.refresh_from_db()
        second_order.refresh_from_db()
        event.refresh_from_db()

        self.assertEqual(second_payment.status, Payment.Status.PENDING)
        self.assertEqual(second_order.status, Order.Status.PENDING)

        self.assertEqual(event.payment_id, self.payment.pk)
        self.assertFalse(event.processed)

    def test_43(self):
        """Duplicate late payment webhook does not duplicate reconciliation."""

        self.order.status = Order.Status.CANCELED
        self.order.save(update_fields=["status"])

        self.payment.status = Payment.Status.CANCELED
        self.payment.save(update_fields=["status"])

        first_response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        second_response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.status_code, status.HTTP_200_OK)

        self.assertEqual(
            PaymentReconciliation.objects.filter(
                payment=self.payment,
                reason=PaymentReconciliation.Reason.LATE_PAYMENT,
                status=PaymentReconciliation.Status.PENDING,
            ).count(),
            1,
        )

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)

    def test_44(self):
        """Approved payment for a canceled order creates reconciliation."""

        self.order.status = Order.Status.CANCELED
        self.order.save(update_fields=["status"])

        self.payment.status = Payment.Status.APPROVED
        self.payment.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.APPROVED)
        self.assertEqual(self.order.status, Order.Status.CANCELED)

        self.assertTrue(
            PaymentReconciliation.objects.filter(
                payment=self.payment,
                reason=PaymentReconciliation.Reason.LATE_PAYMENT,
                status=PaymentReconciliation.Status.PENDING,
            ).exists()
        )

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)

    def test_45(self):
        """Confirmed Asaas payment with failed local status creates reconciliation."""

        self.payment.status = Payment.Status.FAILED
        self.payment.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertEqual(
            self.payment.provider_payment_id,
            "pay_test123",
        )

        reconciliation = PaymentReconciliation.objects.get(
            payment=self.payment,
            reason=PaymentReconciliation.Reason.LATE_PAYMENT,
        )

        self.assertEqual(
            reconciliation.status,
            PaymentReconciliation.Status.PENDING,
        )

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)

    def test_46(self):
        """Confirmed Asaas payment with refunded local status creates reconciliation."""

        self.payment.status = Payment.Status.REFUNDED
        self.payment.save(update_fields=["status"])

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
            **self.headers
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.REFUNDED)
        self.assertEqual(self.order.status, Order.Status.PENDING)
        self.assertEqual(
            self.payment.provider_payment_id,
            "pay_test123",
        )

        reconciliation = PaymentReconciliation.objects.get(
            payment=self.payment,
            reason=PaymentReconciliation.Reason.LATE_PAYMENT,
        )

        self.assertEqual(
            reconciliation.status,
            PaymentReconciliation.Status.PENDING,
        )

        event = AsaasWebhookEvent.objects.get(event_id="evt_test123")
        self.assertTrue(event.processed)

    def test_47(self):
        """Webhook rejects request without authentication token"""

        response = self.client.post(
            self.url,
            data=json.dumps(self.payload),
            content_type="application/json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        self.assertEqual(
            response.data["detail"],
            "Invalid webhook token",
        )

        self.assertFalse(
            AsaasWebhookEvent.objects.filter(
                event_id="evt_test123"
            ).exists()
        )

@override_settings(ASAAS_WEBHOOK_TOKEN="test_webhook_token")
class AsaasWebhookConcurrencyTest(TransactionTestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = "/api/payments/webhook/asaas/"

        self.user = User.objects.create_user(
            first_name="Test",
            last_name="User",
            email="concurrency@email.com",
            password="password123"
        )

        self.store = Store.objects.create(
            owner=self.user,
            name='My Store',
            description='My Store Test',
        )

        self.order = Order.objects.create(
            user=self.user,
            total_amount=Decimal("180.00"),
            status=Order.Status.PENDING,
        )
        self.cancel_url = f"/api/orders/{self.order.pk}/cancel/"

        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("180.00"),
            provider=Payment.Provider.ASAAS,
            status=Payment.Status.PENDING,
            provider_checkout_id="chk_concurrency123"
        )

        self.product = Product.objects.create(
            store=self.store,
            name="Concurrency Product",
            price=Decimal("90.00"),
            stock=8,
            is_active=True,
        )

        self.order_item = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_name=self.product.name,
            unit_price=self.product.price,
            quantity=2
        )

        self.asaas_payment_data = {
            "id": "pay_concurrency123",
            "checkoutSession": "chk_concurrency123",
            "value": 180.00,
            "status": "CONFIRMED",
        }

        patcher = patch(
            "payments.views.get_asaas_payment_by_checkout_session",
            return_value=self.asaas_payment_data,
        )

        self.mock_get_asaas_payment = patcher.start()
        self.addCleanup(patcher.stop)

    def test_01(self):
        """Concurrent duplicate webhook"""

        payload = {
            "id": "evt_concurrency123",
            "event": "CHECKOUT_PAID",
            "checkout": {
                "id": "chk_concurrency123",
                "status": "PAID",
                "externalReference": str(self.payment.reference),
                "items": [{
                    "name":"Concurrency Product",
                    "quantity": 2,
                    "value": 90.00
                }]
            }
        }
        headers = {
            "HTTP_ASAAS_ACCESS_TOKEN": "test_webhook_token",
        }

        barrier = threading.Barrier(2)
        results = []
        errors = []

        def send_webhook():
            close_old_connections()

            try:
                client = APIClient()
                barrier.wait(timeout=10)

                response = client.post(
                    self.url,
                    data=json.dumps(payload),
                    content_type="application/json",
                    **headers
                )

                results.append(response.status_code)
            except Exception as e:
                errors.append(e)
            finally:
                close_old_connections()

        threads = [
            threading.Thread(target=send_webhook),
            threading.Thread(target=send_webhook)
        ]

        for t in threads:
            t.start()

        for t in threads:
            t.join(timeout=20)

        self.assertFalse(any(t.is_alive() for t in threads), "Webhook threads did not finish in time")

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)

        self.assertEqual(results.count(status.HTTP_200_OK), 2)

        self.payment.refresh_from_db()
        self.order.refresh_from_db()

        self.assertEqual(self.payment.status, Payment.Status.APPROVED)
        self.assertEqual(self.order.status, Order.Status.CONFIRMED)

        self.assertEqual(AsaasWebhookEvent.objects.filter(event_id="evt_concurrency123").count(), 1)

        event = AsaasWebhookEvent.objects.get(
            event_id="evt_concurrency123"
        )
        self.assertTrue(event.processed)
        self.assertIsNotNone(event.processed_at)

    def test_02(self):
        """Webhook approval and order cancellation running concurrently."""

        payload = {
            "id": "evt_cancel_race123",
            "event": "CHECKOUT_PAID",
            "checkout": {
                "id": "chk_concurrency123",
                "status": "PAID",
                "externalReference": str(self.payment.reference),
                "items": [{
                    "name":"Concurrency Product",
                    "quantity": 2,
                    "value": 90.00
                }]

            }
        }

        headers = {
            "HTTP_ASAAS_ACCESS_TOKEN": "test_webhook_token"
        }

        barrier = threading.Barrier(2)
        results = {}
        errors = []

        def send_webhook():
            close_old_connections()

            try:
                client = APIClient()
                barrier.wait(timeout=10)

                response = client.post(
                    self.url,
                    data=json.dumps(payload),
                    content_type="application/json",
                    **headers
                )

                results["webhook"] = response.status_code

            except Exception as e:
                errors.append(e)

            finally:
                close_old_connections()

        def cancel_order():
            close_old_connections()

            try:
                client = APIClient()
                client.force_authenticate(user=self.user)

                barrier.wait(timeout=10)

                response = client.post(self.cancel_url)

                results["cancel"] = response.status_code

            except Exception as e:
                errors.append(e)

            finally:
                close_old_connections()

        threads = [
            threading.Thread(target=send_webhook),
            threading.Thread(target=cancel_order),
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join(timeout=20)

        self.assertFalse(
            any(thread.is_alive() for thread in threads),
            "Concurrent requests did not finish in time"
        )

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)

        self.order.refresh_from_db()
        self.payment.refresh_from_db()
        self.product.refresh_from_db()

        if results["cancel"] == status.HTTP_409_CONFLICT:
            self.assertEqual(results["webhook"], status.HTTP_200_OK)

            self.assertEqual(self.order.status, Order.Status.CONFIRMED)
            self.assertEqual(self.payment.status, Payment.Status.APPROVED)
            self.assertEqual(self.product.stock, 8)

            self.assertFalse(
                PaymentReconciliation.objects.filter(
                    payment=self.payment
                ).exists()
            )

        else:
            self.assertEqual(results["cancel"], status.HTTP_200_OK)
            self.assertEqual(results["webhook"], status.HTTP_200_OK)

            self.assertEqual(self.order.status, Order.Status.CANCELED)
            self.assertEqual(self.payment.status, Payment.Status.CANCELED)
            self.assertEqual(self.product.stock, 10)

            reconciliation = PaymentReconciliation.objects.get(
                payment=self.payment,
                reason=PaymentReconciliation.Reason.LATE_PAYMENT,
                status=PaymentReconciliation.Status.PENDING,
            )

            self.assertIn("pay_concurrency123", reconciliation.description)

            event = AsaasWebhookEvent.objects.get(
                event_id="evt_cancel_race123"
            )
            self.assertTrue(event.processed)
