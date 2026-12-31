import logging
import uuid

from datetime import timedelta
from django.utils import timezone
from celery import shared_task
from django.db import transaction
from payments.service import create_asaas_checkout, AsaasError, AsaasUnknownResultError

from payments.models import Payment, PaymentOutbox, PaymentReconciliation

logger = logging.getLogger(__name__)

def ensure_unknown_checkout_reconciliation(payment):
    reconciliation_exists = PaymentReconciliation.objects.filter(
        payment=payment,
        reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
        status=PaymentReconciliation.Status.PENDING
    ).exists()

    if not reconciliation_exists:
        PaymentReconciliation.objects.create(
            payment=payment,
            reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
            status=PaymentReconciliation.Status.PENDING,
            description=(
                "Asaas checkout creation result is unknown. "
                "Verify in Asaas whether a checkout was created "
                "before resolving this reconciliation."
            )
        )

@shared_task(name='payments.create_asaas_checkout')
def create_asaas_checkout_task(payment_id):
    try:
        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(id=payment_id)

            if payment.checkout_status == Payment.CheckoutStatus.CREATED:
                return 'Checkout already created'

            if payment.status != Payment.Status.PENDING:
                return 'Payment is no longer pending'

            now = timezone.now()

            if payment.checkout_status == Payment.CheckoutStatus.PROCESSING:

                if payment.checkout_locked_until and payment.checkout_locked_until > now:
                    return 'Checkout already processing'

                payment.checkout_status = Payment.CheckoutStatus.UNKNOWN
                payment.checkout_locked_until = None

                payment.save(
                    update_fields=[
                        'checkout_status',
                        'checkout_locked_until',
                        'updated_at'
                    ]
                )

                ensure_unknown_checkout_reconciliation(payment)

                return 'Checkout lease expired and requires reconciliation'


            if payment.checkout_status == Payment.CheckoutStatus.UNKNOWN:
                ensure_unknown_checkout_reconciliation(payment)
                return 'Checkout result is unknown and requires reconciliation'

            attempt_id = uuid.uuid4()

            payment.checkout_status = Payment.CheckoutStatus.PROCESSING
            payment.checkout_attempt_id = attempt_id
            payment.checkout_locked_until = now + timedelta(minutes=2)

            payment.save(update_fields=[
                'checkout_status',
                'checkout_attempt_id',
                'checkout_locked_until',
                'updated_at'
            ])

    except Payment.DoesNotExist:
        logger.warning('Payment %s does not exist', payment_id)
        return 'Payment does not exist'

    try:
        checkout = create_asaas_checkout(payment)

        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(id=payment_id)

            if (
                payment.checkout_attempt_id != attempt_id
                or payment.checkout_status not in [
                Payment.CheckoutStatus.PROCESSING,
                Payment.CheckoutStatus.UNKNOWN
            ]
                or payment.status != Payment.Status.PENDING
            ):
                logger.warning('Checkout attempt %s no longer owns payment %s', attempt_id, payment_id)
                return 'Checkout attempt is no longer valid'

            payment.provider = Payment.Provider.ASAAS
            payment.provider_checkout_id = checkout['checkout_id']
            payment.provider_checkout_url = checkout['checkout_url']
            payment.checkout_status = Payment.CheckoutStatus.CREATED
            payment.checkout_locked_until = None

            payment.save(
                update_fields=[
                    'provider',
                    'provider_checkout_id',
                    'provider_checkout_url',
                    'checkout_status',
                    'checkout_locked_until',
                    'updated_at'
                ]
            )

            PaymentReconciliation.objects.filter(
                payment=payment,
                reason=PaymentReconciliation.Reason.UNKNOWN_CHECKOUT,
                status=PaymentReconciliation.Status.PENDING
            ).update(
                status=PaymentReconciliation.Status.RESOLVED,
                resolution_notes=(
                    "Automatically resolved: Asaas checkout creation "
                    "was subsequently confirmed by the original task."
                ),
                resolved_at=timezone.now()
            )

        logger.info('Asaas checkout created for payment %s', payment_id)

        return {'checkout_id': checkout['checkout_id'], 'checkout_url': checkout['checkout_url']}

    except Payment.DoesNotExist:
        logger.warning(
            'Payment %s was deleted while creating Asaas checkout', payment_id
        )
        return 'Payment does not exist'

    except AsaasUnknownResultError:
        logger.exception('Asaas checkout result is unknown for payment %s', payment_id)

        with transaction.atomic():
            payment = Payment.objects.select_for_update().filter(id=payment_id).first()

            if payment is None:
                logger.warning('Payment %s no longer exists', payment_id)
                return "Payment does not exist"

            if (
                payment.checkout_attempt_id == attempt_id
                and payment.checkout_status == Payment.CheckoutStatus.PROCESSING
            ):
                payment.checkout_status = Payment.CheckoutStatus.UNKNOWN
                payment.checkout_locked_until = None

                payment.save(
                    update_fields=[
                        'checkout_status',
                        'checkout_locked_until',
                        'updated_at'
                    ]
                )

                ensure_unknown_checkout_reconciliation(payment)

        return 'Checkout creation result is unknown'

    except AsaasError:
        logger.exception('Asaas checkout failed for payment %s', payment_id)

        with transaction.atomic():
            payment = Payment.objects.select_for_update().filter(id=payment_id).first()

            if payment is None:
                logger.warning('Payment %s no longer exists', payment_id)
                return "Payment does not exist"

            if (
                payment.checkout_attempt_id == attempt_id
                and payment.checkout_status == Payment.CheckoutStatus.PROCESSING
            ):
                payment.checkout_status = Payment.CheckoutStatus.FAILED
                payment.checkout_locked_until = None

                payment.save(
                    update_fields=[
                        'checkout_status',
                        'checkout_locked_until',
                        'updated_at'
                    ]
                )

        return "Checkout creation failed"

    except Exception:
        logger.exception('Unexpected error while creating checkout for payment %s', payment_id)

        with transaction.atomic():
            payment = Payment.objects.select_for_update().filter(id=payment_id).first()

            if payment is None:
                logger.warning('Payment %s no longer exists', payment_id)
                return "Payment does not exist"

            if (
                    payment.checkout_attempt_id == attempt_id
                    and payment.checkout_status == Payment.CheckoutStatus.PROCESSING
            ):
                payment.checkout_status = Payment.CheckoutStatus.UNKNOWN
                payment.checkout_locked_until = None

                payment.save(
                    update_fields=[
                        'checkout_status',
                        'checkout_locked_until',
                        'updated_at'
                    ]
                )

                ensure_unknown_checkout_reconciliation(payment)

        raise

@shared_task(name='payments.dispatch_checkout_outbox')
def dispatch_checkout_outbox():
    now = timezone.now()
    lease_until = now + timedelta(minutes=2)

    with transaction.atomic():
        outbox_event = list(
            PaymentOutbox.objects.select_for_update(skip_locked=True).filter(
                status__in=[
                    PaymentOutbox.Status.PENDING,
                    PaymentOutbox.Status.PROCESSING
                ], available_at__lte=now
            )
            .order_by('created_at')[:50]
        )

        for event in outbox_event:
            event.status = PaymentOutbox.Status.PROCESSING
            event.available_at = lease_until
            event.reservation_id = uuid.uuid4()
            event.attempts += 1

        PaymentOutbox.objects.bulk_update(
            outbox_event, ['status', 'available_at', 'reservation_id', 'attempts']
        )

    published_count = 0
    for event in outbox_event:
        try:
            create_asaas_checkout_task.delay(event.payment_id)

            with transaction.atomic():
                updated = PaymentOutbox.objects.filter(
                    id=event.id,
                    status=PaymentOutbox.Status.PROCESSING,
                    reservation_id=event.reservation_id
                ).update(
                    status=PaymentOutbox.Status.PUBLISHED,
                    published_at=timezone.now(),
                    last_error=''
                )

                if updated:
                    published_count += 1

        except Exception as exc:
            logger.exception(
                'Failed to publish checkout task for outbox event %s', event.id
            )

            PaymentOutbox.objects.filter(
                id=event.id,
                status=PaymentOutbox.Status.PROCESSING,
                reservation_id=event.reservation_id
            ).update(last_error=str(exc))

    return published_count
