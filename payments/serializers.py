from rest_framework import serializers

from .models import Payment

class PaymentSerializer(serializers.ModelSerializer):
    checkout_url = serializers.URLField(source='provider_checkout_url', read_only=True)

    class Meta:
        model = Payment
        fields = (
            'id',
            'reference',
            'order',
            'provider',
            'status',
            'checkout_status',
            'amount',
            'currency',
            'provider_payment_id',
            'checkout_url',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'reference',
            'status',
            'checkout_status',
            'amount',
            'currency',
            'provider_payment_id',
            'checkout_url',
            'created_at',
            'updated_at',
        )