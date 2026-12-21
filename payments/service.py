import requests
import logging

from django.conf import settings

from decimal import Decimal

from urllib.parse import urlparse

logger = logging.getLogger(__name__)

class AsaasError(Exception):
    """Base exception for Asaas integration"""

class AsaasConfigurationError(AsaasError):
    """Invalid Asaas configuration"""

class AsaasValidationError(AsaasError):
    """Invalid checkout data or response"""

class AsaasRequestRejectedError(AsaasError):
    """Asaas rejected the request"""

class AsaasUnknownResultError(AsaasError):
    """The checkout creation result is unknown"""

def create_asaas_checkout(payment):
    if not settings.ASAAS_API_KEY:
        raise AsaasConfigurationError("The Asaas API key is not configured")

    expected_host =settings.ASAAS_CHECKOUT_HOST

    if not expected_host:
        raise AsaasConfigurationError('Asaas checkout host is not configured')

    order = payment.order

    items = []
    items_total = Decimal("0.00")

    for item in order.items.all():
        items_total += item.unit_price * item.quantity

        items.append({
            "name": item.product_name,
            "quantity": item.quantity,
            "value":str(item.unit_price),
        })

    if not items:
        raise AsaasValidationError("It is not possible to create a Checkout for an order with no items")

    if items_total != payment.amount:
        raise AsaasValidationError("The payment amount does not match the order items total")

    payload = {
        "billingTypes": ["PIX", "CREDIT_CARD"],
        "chargeTypes":["DETACHED"],
        "externalReference":str(payment.reference),
        "minutesToExpire":60,
        "callback": {
            "successUrl":settings.ASAAS_SUCCESS_URL,
            "cancelUrl":settings.ASAAS_CANCEL_URL,
            "expiredUrl":settings.ASAAS_EXPIRED_URL,
        },
        "items": items,
    }
    url = f"{settings.ASAAS_BASE_URL.rstrip('/')}/checkouts"

    try:
        response = requests.post(
            url,
            headers={
                "access_token": settings.ASAAS_API_KEY,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json=payload,
            timeout=15,
        )
        if not response.ok:
            logger.error(
                "Asaas checkout request failed with HTTP status %s",
                response.status_code
            )

        response.raise_for_status()
        data = response.json()

        if not isinstance(data, dict):
            raise AsaasUnknownResultError(
                "Asaas returned an invalid response format; checkout creation result is unknown"
            )

    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None

        if status_code in (408, 409, 429):
            raise AsaasUnknownResultError(
                f'Checkout creation result is uncertain (HTTP {status_code})'
            ) from exc

        if status_code is not None and 400 <= status_code < 500:
            raise AsaasRequestRejectedError(
                f'Asaas rejected the checkout request (HTTP {status_code})'
            ) from exc

        raise AsaasUnknownResultError(
            f'Unknown checkout creation result (HTTP {status_code})'
        ) from exc

    except requests.RequestException as exc:
        raise AsaasUnknownResultError(
            f"The checkout creation result is unknown due to a communication error"
        ) from exc

    except ValueError as exc:
        raise AsaasUnknownResultError(
            "Asaas returned an invalid response; checkout creation result is unknown"
        ) from exc

    checkout_id = data.get("id")

    if not isinstance(checkout_id, str) or not checkout_id.strip():
        raise AsaasUnknownResultError("The response from Asaas does not contain the Checkout identifier.")

    checkout_link = data.get("link")

    if not isinstance(checkout_link, str) or not checkout_link.strip():
        raise AsaasUnknownResultError(
            "The response from Asaas does not contain the Checkout link."
        )

    parsed_url = urlparse(checkout_link)

    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise AsaasUnknownResultError("Asaas created a checkout but returned an invalid Checkout URL")

    if parsed_url.hostname != expected_host:
        raise AsaasUnknownResultError("Asaas returned an unexpected Checkout domain")

    return {"checkout_id": checkout_id, "checkout_url": checkout_link}

def get_asaas_payment_by_checkout_session(checkout_id):
    if not settings.ASAAS_API_KEY:
        raise AsaasConfigurationError('The Asaas API key is not configured')

    if not isinstance(checkout_id, str) or not checkout_id.strip():
        raise AsaasValidationError('Invalid Asaas checkout identifier')

    url = f"{settings.ASAAS_BASE_URL.rstrip('/')}/payments"

    try:
        response = requests.get(
            url,
            headers={
                "access_token": settings.ASAAS_API_KEY,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            params={"checkoutSession": checkout_id},
            timeout=15,
        )

        response.raise_for_status()
        data = response.json()

    except requests.HTTPError as exc:
        status_code = (exc.response.status_code if exc.response is not None else None)

        if status_code is not None and 400 <= status_code < 500:
            raise AsaasRequestRejectedError(f"Asaas rejected the payment lookup (HTTP {status_code})") from exc

        raise AsaasUnknownResultError(
            f"Unknown payment lookup result (HTTP {status_code})"
        ) from exc

    except requests.RequestException as exc:
        raise AsaasUnknownResultError(
            "Payment lookup failed due to a communication error"
        ) from exc

    except ValueError as exc:
        raise AsaasUnknownResultError(
            "Asaas returned an invalid JSON response"
        ) from exc

    if not isinstance(data, dict):
        raise AsaasUnknownResultError(
            "Invalid Asaas payment list response"
        )

    payments = data.get("data")

    total_count = data.get("totalCount")

    if not isinstance(total_count, int) or isinstance(total_count, bool):
        raise AsaasValidationError("Invalid Asaas payment count")

    if total_count == 0:
        raise AsaasUnknownResultError("No payment was found for this checkout session")

    if total_count != 1:
        raise AsaasValidationError("Expected exactly one payment for the checkout session")

    if not isinstance(payments, list):
        raise AsaasValidationError("Invalid Asaas payment list")

    if not payments:
        raise AsaasUnknownResultError("No payment was found for this checkout session")

    if len(payments) != 1:
        raise AsaasValidationError("Multiple payments found for the checkout session")

    asaas_payment = payments[0]

    if not isinstance(asaas_payment, dict):
        raise AsaasValidationError("Invalid payment object returned by Asaas")

    if asaas_payment.get("checkoutSession") != checkout_id:
        raise AsaasValidationError("Asaas payment checkout session does not match")

    payment_id = asaas_payment.get("id")

    if not isinstance(payment_id, str) or not payment_id.strip():
        raise AsaasValidationError("Asaas payment identifier is missing")

    return asaas_payment
