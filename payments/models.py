import uuid

from django.db import models
from django.db.models import Q
from orders.models import Order

class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        FAILED = 'failed', 'Failed'
        CANCELED = 'canceled', 'Canceled'
        REFUNDED = 'refunded', 'Refunded'

    class Provider(models.TextChoices):
        ASAAS = 'asaas', 'Asaas'
        MANUAL = 'manual', 'Manual'

    class CheckoutStatus(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        PROCESSING = 'processing', 'Processing'
        CREATED = 'created', 'Created'
        FAILED = 'failed', 'Failed'
        UNKNOWN = 'unknown', 'Unknown'

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='payments')
    reference = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    provider = models.CharField(choices=Provider.choices, max_length=20, default=Provider.MANUAL)
    status = models.CharField(choices=Status.choices, max_length=20, default=Status.PENDING)
    checkout_status = models.CharField(choices=CheckoutStatus.choices, max_length=20, default=CheckoutStatus.QUEUED)
    checkout_attempt_id = models.UUIDField(null=True, blank=True, editable=False)
    checkout_locked_until = models.DateTimeField(null=True, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="BRL")
    provider_payment_id = models.CharField(max_length=255, blank=True)
    provider_checkout_id = models.CharField(max_length=100, blank=True)

    provider_checkout_url = models.URLField(
        max_length=500, blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['order'],
                condition=Q(status='pending'),
                name='unique_pending_payment_per_order',
            ),
            models.UniqueConstraint(
                fields=['provider_checkout_id'],
                condition=Q(provider='asaas') & ~Q(provider_checkout_id=''),
                name='unique_asaas_checkout_id',
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='payment_amount_gt_zero',
            )
        ]

    def __str__(self):
        return f'Payment {self.reference} - {self.status}'

class AsaasWebhookEvent(models.Model):
    event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=100)
    processed = models.BooleanField(default=False)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='webhook_events', null=True, blank=True)

    def __str__(self):
        return f'{self.event_type} - {self.event_id}'

class PaymentOutbox(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        PROCESSING = 'processing', 'Processing'
        PUBLISHED = 'published', 'Published'

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='outbox_events')
    status = models.CharField(choices=Status.choices, max_length=20, default=Status.PENDING)
    reservation_id = models.UUIDField(null=True, blank=True, editable=False)

    attempts = models.PositiveIntegerField(default=0)
    available_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['status', 'available_at'],
            name='pay_outbox_status_avail_idx',
            )
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['payment'],
                name='unique_outbox_event_per_payment',
            )
        ]

    def __str__(self):
        return f'PaymentOutbox #{self.pk} - {self.status}'

class PaymentReconciliation(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        RESOLVED = 'resolved', 'Resolved'

    class Reason(models.TextChoices):
        LATE_PAYMENT = 'late_payment', 'Late Payment'
        UNKNOWN_CHECKOUT = 'unknown_checkout', 'Unknown Checkout'

    payment = models.ForeignKey(
        Payment,
        on_delete=models.PROTECT,
        related_name='reconciliations',
    )

    reason = models.CharField(choices=Reason.choices, max_length=30)
    status = models.CharField(choices=Status.choices, max_length=20, default=Status.PENDING)

    description = models.TextField(blank=True)
    resolution_notes = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'Payment reconciliation #{self.pk} - {self.status}'