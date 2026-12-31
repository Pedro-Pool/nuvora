import json
import secrets
import logging
import uuid

from django.db import transaction
from django.http import HttpResponse
from django.conf import settings
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.response import Response
from rest_framework.views import APIView
from drf_spectacular.utils import extend_schema
from decimal import Decimal, InvalidOperation
from collections import Counter
from urllib.parse import urlparse

from orders.models import Order
from .models import Payment, AsaasWebhookEvent, PaymentOutbox, PaymentReconciliation
from .serializers import PaymentSerializer
from .service import get_asaas_payment_by_checkout_session, AsaasError

logger = logging.getLogger(__name__)

class _PaymentCreateRequestSerializer(serializers.Serializer):
    order = serializers.IntegerField(min_value=1)


class PaymentListCreateView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'payment_create'

    @extend_schema(responses={200: PaymentSerializer(many=True)})
    def get(self, request):
        payments = (Payment.objects
        .filter(order__user=request.user)
        .select_related("order")
        .order_by("-created_at")
        )

        serializer = PaymentSerializer(payments, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        request=_PaymentCreateRequestSerializer,
        responses={
            202: PaymentSerializer,
            400: serializers.Serializer,
            404: serializers.Serializer,
            409: serializers.Serializer,
        },
    )
    def post(self, request):
        order_id = request.data.get('order')

        if not order_id:
            return Response(
                {"detail": "The order field is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            order_id = int(order_id)
        except (ValueError, TypeError):
            return Response(
                {"detail": "Invalid ID"},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            try:
                order = Order.objects.select_for_update().get(
                    pk=order_id,
                    user=request.user
                )
            except Order.DoesNotExist:
                return Response(
                    {"detail": "Order not found"},
                    status=status.HTTP_404_NOT_FOUND
                )

            if order.status not in (
                    Order.Status.PENDING,
                    Order.Status.CONFIRMED
            ):
                return Response(
                    {"detail": "This order is not eligible for payment"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payments = Payment.objects.filter(order=order)

            if payments.filter(status=Payment.Status.APPROVED).exists():
                return Response(
                    {"detail": "This order has already been paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payment = payments.filter(
                status=Payment.Status.PENDING
            ).first()

            if payment:
                if payment.checkout_status != Payment.CheckoutStatus.FAILED:
                    return Response(
                        {"detail": "A pending payment already exists for this order"},
                        status=status.HTTP_409_CONFLICT
                    )

                payment = Payment.objects.select_for_update().get(pk=payment.pk)

                if payment.checkout_status != Payment.CheckoutStatus.FAILED:
                    return Response(
                        {"detail": "Payment checkout is no longer eligible for retry"},
                        status=status.HTTP_409_CONFLICT
                    )

                reconciliation_pending = payment.reconciliations.filter(
                    status=PaymentReconciliation.Status.PENDING
                ).exists()

                if reconciliation_pending:
                    return Response(
                        {"detail": "Payment requires reconciliation before retry"},
                        status=status.HTTP_409_CONFLICT
                    )

                try:
                    outbox = PaymentOutbox.objects.select_for_update().get(
                        payment=payment
                    )
                except PaymentOutbox.DoesNotExist:
                    return Response(
                        {"detail": "Payment outbox not found"},
                        status=status.HTTP_409_CONFLICT
                    )

                if outbox.status == PaymentOutbox.Status.PROCESSING:
                    return Response(
                        {"detail": "Payment checkout is still being dispatched"},
                        status=status.HTTP_409_CONFLICT
                    )

                outbox.status = PaymentOutbox.Status.PENDING
                outbox.available_at = timezone.now()
                outbox.reservation_id = None
                outbox.published_at = None
                outbox.last_error = ''

                outbox.save(update_fields=[
                    'status',
                    'available_at',
                    'reservation_id',
                    'published_at',
                    'last_error'
                ])

                serializer = PaymentSerializer(payment)
                return Response(serializer.data, status=status.HTTP_202_ACCEPTED)

            payment = Payment.objects.create(
                order=order,
                amount=order.total_amount,
                currency="BRL",
                provider=Payment.Provider.ASAAS,
                status=Payment.Status.PENDING,
            )

            PaymentOutbox.objects.create(
                payment=payment,
                available_at=timezone.now()
            )

            serializer = PaymentSerializer(payment)

            return Response(
                serializer.data,
                status=status.HTTP_202_ACCEPTED
            )

class PaymentDetailView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = PaymentSerializer

    @extend_schema(responses={200: PaymentSerializer, 404: serializers.Serializer})
    def get(self, request, payment_id):
        try:
            payment = (Payment.objects.select_related("order").get(pk=payment_id, order__user=request.user))
        except Payment.DoesNotExist:
            return Response({"detail": "Payment not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = PaymentSerializer(payment)
        return Response(serializer.data, status=status.HTTP_200_OK)

class CheckoutReturnView(APIView):
    permission_classes = []

    @extend_schema(exclude=True)
    def get(self, request):
        return HttpResponse("Checkout response received ""The payment status needs to be confirmed")

class CheckoutCancelView(APIView):
    permission_classes = []

    @extend_schema(exclude=True)
    def get(self, request):
        return HttpResponse("Checkout canceled or interrupted""The payment status has not been changed")

@method_decorator(csrf_exempt, name='dispatch')
@extend_schema(exclude=True)
class AsaasWebhookEventView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        expected_token = getattr(
            settings,
            "ASAAS_WEBHOOK_TOKEN",
            "",
        )
        received_token = request.headers.get("asaas-access-token","")

        if (
            not expected_token
            or not received_token
            or not secrets.compare_digest(received_token, expected_token)
        ):
            return Response({"detail": "Invalid webhook token"}, status=status.HTTP_401_UNAUTHORIZED)

        try:
            payload = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return Response({"detail":"Invalid JSON"}, status=status.HTTP_400_BAD_REQUEST)

        if not isinstance(payload, dict):
            return Response({"detail":"JSON body must be an object"}, status=status.HTTP_400_BAD_REQUEST)

        event_id = payload.get("id")
        event_type = payload.get("event")

        if not isinstance(event_id, str) or not event_id.strip():
            return Response({"detail":"Missing or invalid event ID"}, status=status.HTTP_400_BAD_REQUEST)

        if not isinstance(event_type, str) or not event_type.strip():
            return Response({"detail": "Missing or invalid event type"}, status=status.HTTP_400_BAD_REQUEST)

        if event_type not in ("CHECKOUT_CREATED", "CHECKOUT_PAID"):
            return Response({"detail": "Event ignored"}, status=status.HTTP_200_OK)

        checkout = payload.get("checkout") or {}

        if not isinstance(checkout, dict):
            return Response({"detail": "Missing or invalid checkout object"}, status=status.HTTP_400_BAD_REQUEST)

        checkout_id = checkout.get("id")

        if not isinstance(checkout_id, str) or not checkout_id.strip():
            return Response({"detail": "Missing or invalid checkout ID"}, status=status.HTTP_400_BAD_REQUEST)

        external_reference = checkout.get("externalReference")

        if not isinstance(external_reference, str) or not external_reference.strip():
            return Response(
                {"detail": "Missing or invalid checkout external reference"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            external_reference_uuid = uuid.UUID(external_reference)
        except ValueError:
            return Response({"detail":"Invalid checkout external reference"}, status=status.HTTP_400_BAD_REQUEST)

        expected_checkout_status = {
            "CHECKOUT_CREATED":"ACTIVE",
            "CHECKOUT_PAID":"PAID"
        }

        if checkout.get("status") != expected_checkout_status[event_type]:
            return Response({"detail": "Checkout status does not match event type"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            if event_type == 'CHECKOUT_CREATED':
                payment_lookup = Payment.objects.only(
                    "id",
                    "order_id",
                    "reference",
                    "provider_checkout_id"
                ).get(
                    provider=Payment.Provider.ASAAS,
                    reference=external_reference_uuid
                )
            else:
                payment_lookup = Payment.objects.only(
                    "id",
                    "order_id",
                    "reference",
                    "provider_checkout_id"
                ).get(
                    provider=Payment.Provider.ASAAS,
                    provider_checkout_id=checkout_id
                )
        except Payment.DoesNotExist:
            return Response({"detail": "Payment does not exist"}, status=status.HTTP_404_NOT_FOUND)

        if payment_lookup.reference != external_reference_uuid:
            return Response({"detail": "Checkout external reference mismatch"}, status=status.HTTP_400_BAD_REQUEST)

        if str(payment_lookup.reference) != external_reference:
            return Response({"detail": "Checkout external reference mismatch"}, status=status.HTTP_400_BAD_REQUEST)

        existing_event = AsaasWebhookEvent.objects.filter(
            event_id=event_id
        ).values("event_type", "payment_id", "processed").first()

        if existing_event:
            if existing_event["event_type"] != event_type:
                return Response({"detail": "Event detail mismatch"}, status=status.HTTP_400_BAD_REQUEST)

            if (
                existing_event['payment_id'] is not None
                and existing_event['payment_id'] != payment_lookup.pk
            ):
                return Response({"detail": "Event payment mismatch"}, status=status.HTTP_409_CONFLICT)

            if (
                existing_event["processed"]
                and existing_event["payment_id"] == payment_lookup.pk
            ):
                return Response({"detail": "Event already processed"}, status=status.HTTP_200_OK)

        asaas_payment_data = None

        if event_type == 'CHECKOUT_PAID':
            try:
                asaas_payment_data = get_asaas_payment_by_checkout_session(checkout_id)

            except AsaasError:
                logger.exception("Failed to retrieve Asaas payment for checkout %s", checkout_id)

                return Response({"detail":"Unable to verify Asaas payment"}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        if event_type == 'CHECKOUT_PAID':
            asaas_payment_id = asaas_payment_data.get("id")
            asaas_checkout_session = asaas_payment_data.get("checkoutSession")
            asaas_payment_value = asaas_payment_data.get("value")
            asaas_payment_status = asaas_payment_data.get("status")

            if (
                not isinstance(asaas_payment_id, str)
                or not asaas_payment_id.strip()
            ):
                return Response({"detail": "Invalid Asaas payment ID"}, status=status.HTTP_400_BAD_REQUEST)

            if asaas_checkout_session != checkout_id:
                return Response({"detail": "Asaas checkout session mismatch"}, status=status.HTTP_400_BAD_REQUEST)

            if isinstance(asaas_payment_value, bool):
                return Response({"detail": "Invalid Asaas payment value"}, status=status.HTTP_400_BAD_REQUEST)

            try:
                asaas_payment_value = Decimal(str(asaas_payment_value))
            except (ValueError, TypeError, InvalidOperation):
                return Response({"detail": "Invalid Asaas payment value"}, status=status.HTTP_400_BAD_REQUEST)

            if not asaas_payment_value.is_finite() or asaas_payment_value <= 0:
                return Response({"detail": "Invalid Asaas payment value"}, status=status.HTTP_400_BAD_REQUEST)

            if asaas_payment_status != 'CONFIRMED':
                return Response({"detail": "Asaas payment is not confirmed"}, status=status.HTTP_409_CONFLICT)

        with (transaction.atomic()):
            if event_type == "CHECKOUT_CREATED":
                try:
                    payment_lookup = Payment.objects.only(
                        "id", "order_id", "reference", "provider_checkout_id"
                    ).get(
                        provider=Payment.Provider.ASAAS, reference=external_reference_uuid
                    )
                except Payment.DoesNotExist:
                    return Response({"detail": "Payment not found"}, status=status.HTTP_404_NOT_FOUND)

            if payment_lookup.reference != external_reference_uuid:
                return Response({"detail":"Checkout external reference mismatch"}, status=status.HTTP_400_BAD_REQUEST)

            if str(payment_lookup.reference) != external_reference:
                return Response({"detail":"Checkout external reference mismatch"}, status=status.HTTP_400_BAD_REQUEST)

            try:
                order = Order.objects.select_for_update().get(pk=payment_lookup.order_id)
            except Order.DoesNotExist:
                return Response({"detail": "Order not found"}, status=status.HTTP_404_NOT_FOUND)

            try:
                if event_type == 'CHECKOUT_CREATED':
                    payment = (
                        Payment.objects.select_for_update()
                        .get(
                            pk=payment_lookup.pk,
                            provider=Payment.Provider.ASAAS,
                            reference=external_reference_uuid
                        )
                    )
                else:
                    payment = (
                        Payment.objects.select_for_update()
                        .get(
                            pk=payment_lookup.pk,
                            provider=Payment.Provider.ASAAS,
                            provider_checkout_id=checkout_id
                        )
                    )
            except Payment.DoesNotExist:
                return Response({"detail": "Payment not found"}, status=status.HTTP_404_NOT_FOUND)

            if (
                    event_type == 'CHECKOUT_PAID'
                    and asaas_payment_value != payment.amount
            ):
                return Response({"detail": "Asaas payment amount does not match"}, status=status.HTTP_400_BAD_REQUEST)

            event, created = AsaasWebhookEvent.objects.get_or_create(
                event_id=event_id,
                defaults={"event_type":event_type, "payment":payment}
            )

            event = AsaasWebhookEvent.objects.select_for_update().get(pk=event.pk)

            if event.event_type != event_type:
                return Response({"detail":"Event detail mismatch"}, status=status.HTTP_400_BAD_REQUEST)

            if event.payment_id is None:
                event.payment = payment
                event.save(update_fields=["payment"])
            elif event.payment_id != payment.pk:
                return Response({"detail":"Event payment mismatch"}, status=status.HTTP_409_CONFLICT)

            if event.processed:
                return Response({"detail":"Event already processed"}, status=status.HTTP_200_OK)

            if event_type == "CHECKOUT_PAID":
                if payment.status not in(
                        Payment.Status.PENDING,
                        Payment.Status.APPROVED,
                        Payment.Status.CANCELED,
                        Payment.Status.FAILED,
                        Payment.Status.REFUNDED
                ):
                    return Response({"detail":"Payment is not eligible for approval"}, status=status.HTTP_409_CONFLICT)

                if order.status not in (
                        Order.Status.PENDING,
                        Order.Status.CONFIRMED,
                        Order.Status.CANCELED
                ):
                    return Response({"detail":"Order is not eligible for payment approval"}, status=status.HTTP_409_CONFLICT)
            else:
                if order.status not in (
                        Order.Status.PENDING,
                        Order.Status.CONFIRMED,
                        Order.Status.CANCELED
                ):
                    return Response({"detail":"Order is not eligible for payment approval"}, status=status.HTTP_409_CONFLICT)

            order_items = list(order.items.values(
                "product_name",
                "unit_price",
                "quantity"
            ))

            items = checkout.get("items")

            if not isinstance(items, list) or not items:
                return Response({"detail": "Invalid checkout items"}, status=status.HTTP_400_BAD_REQUEST)

            if len(items) != len(order_items):
                return Response({"detail": "Checkout items do not match order items"}, status=status.HTTP_400_BAD_REQUEST)

            checkout_total = Decimal("0.00")
            expected_items = Counter(
                (
                    item["product_name"],
                    item["unit_price"],
                    item["quantity"]
                )
                for item in order_items
            )

            received_items = Counter()

            try:
                for item in items:
                    if not isinstance(item, dict):
                        raise ValueError

                    quantity = item.get("quantity")
                    value = item.get("value")
                    product_name = item.get("name")

                    if not isinstance(product_name, str) or not product_name.strip():
                        raise ValueError

                    if isinstance(quantity, bool) or isinstance(value, bool):
                        raise ValueError

                    quantity = Decimal(str(quantity))
                    value = Decimal(str(value))

                    if (not quantity.is_finite()
                            or not value.is_finite()
                            or quantity <= 0
                            or value <= 0
                            or quantity != quantity.to_integral_value()
                    ):
                        raise ValueError

                    received_items.update([
                        (
                            product_name,
                            value,
                            int(quantity),
                        )
                    ])

                    checkout_total += quantity * value

            except (ValueError, TypeError, InvalidOperation):
                return Response({"detail": "Invalid checkout item values"}, status=status.HTTP_400_BAD_REQUEST)

            if received_items != expected_items:
                return Response({"detail":"Checkout items do not match order items"}, status=status.HTTP_400_BAD_REQUEST)

            if checkout_total != payment.amount:
                return Response({"detail": "Checkout amount does not match payment amount"}, status=status.HTTP_400_BAD_REQUEST)

            if event_type == 'CHECKOUT_CREATED':
                checkout_link = checkout.get("link")

                if (
                        not isinstance(checkout_link, str)
                        or not checkout_link.strip()
                        or checkout_link != checkout_link.strip()
                ):
                    return Response({"detail":"Missing or invalid checkout link"}, status=status.HTTP_400_BAD_REQUEST)

                expected_checkout_host = (
                        getattr(settings, "ASAAS_CHECKOUT_HOST", "") or ""
                ).strip().lower()

                parsed_checkout_link = urlparse(checkout_link)

                if (
                        not expected_checkout_host
                        or parsed_checkout_link.scheme != 'https'
                        or parsed_checkout_link.hostname != expected_checkout_host
                        or parsed_checkout_link.username is not None
                        or parsed_checkout_link.password is not None
                ):
                    return Response({"detail":"Invalid checkout link"}, status=status.HTTP_400_BAD_REQUEST)

                if payment.provider_checkout_id and payment.provider_checkout_id != checkout_id:
                    return Response({"detail": "Checkout ID mismatch"}, status=status.HTTP_409_CONFLICT)

                if (
                        payment.provider_checkout_url
                        and payment.provider_checkout_url != checkout_link
                ):
                    return Response({"detail": "Checkout URL mismatch"}, status=status.HTTP_409_CONFLICT)

                payment.provider_checkout_id = checkout_id
                payment.provider_checkout_url = checkout_link
                payment.checkout_status = Payment.CheckoutStatus.CREATED
                payment.checkout_locked_until = None

                payment.save(update_fields=[
                    "provider_checkout_id",
                    "provider_checkout_url",
                    "checkout_status",
                    "checkout_locked_until",
                    "updated_at"
                ])

                PaymentReconciliation.objects.filter(
                    payment=payment,
                    reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
                    status=PaymentReconciliation.Status.PENDING
                ).update(
                    status=PaymentReconciliation.Status.RESOLVED,
                    resolution_notes=(
                        "Automatically resolved: Asaas CHECKOUT_CREATED webhook "
                        "confirmed that the checkout exists."
                    ),
                    resolved_at=timezone.now()
                )

                event.processed = True
                event.processed_at = timezone.now()
                event.save(update_fields=["processed", "processed_at"])

                return Response({"detail":"Checkout creation confirmed"}, status=status.HTTP_200_OK)

            if (
                    payment.provider_payment_id
                    and payment.provider_payment_id != asaas_payment_id
            ):
                return Response({"detail": "Asaas payment ID mismatch"}, status=status.HTTP_409_CONFLICT)

            late_payment = (
                payment.status not in (
                    Payment.Status.PENDING,
                    Payment.Status.APPROVED
               )
            ) or order.status == Order.Status.CANCELED

            payment.provider_payment_id = asaas_payment_id

            if late_payment:
                payment.save(update_fields=["provider_payment_id", "updated_at"])

                reconciliation_exists = PaymentReconciliation.objects.filter(
                    payment=payment,
                    reason=PaymentReconciliation.Reason.LATE_PAYMENT,
                    status=PaymentReconciliation.Status.PENDING
                ).exists()

                if not reconciliation_exists:
                    PaymentReconciliation.objects.create(
                        payment=payment,
                        reason=PaymentReconciliation.Reason.LATE_PAYMENT,
                        description=(
                            f'Asaas confirmed payment {asaas_payment_id}, '
                            f'but the local payment status is {payment.status} '
                            f'and the order status is {order.status} '
                            'Manual review is required'
                        )
                    )
            else:

                if payment.status == Payment.Status.PENDING:
                    payment.status = Payment.Status.APPROVED

                payment.provider_payment_id = asaas_payment_id

                payment.save(update_fields=["provider_payment_id", "status", "updated_at"])

                if order.status == Order.Status.PENDING:
                    order.status = Order.Status.CONFIRMED
                    order.save(update_fields=["status", "updated_at"])

            event.processed = True
            event.processed_at = timezone.now()
            event.save(update_fields=["processed", "processed_at"])

        return Response({"detail":"Webhook processed"}, status=status.HTTP_200_OK)
