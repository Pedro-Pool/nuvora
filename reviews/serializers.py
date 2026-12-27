from rest_framework import serializers
from django.core.validators import MinLengthValidator, MaxValueValidator, MinValueValidator

from .models import Review

class ReviewSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source='user.first_name', read_only=True)
    product = serializers.PrimaryKeyRelatedField(read_only=True)

    order_item = serializers.PrimaryKeyRelatedField(
        queryset=Review._meta.get_field('order_item').remote_field.model.objects.all(),
        write_only=True,
        required=True,
    )

    rating = serializers.IntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )

    class Meta:
        model = Review
        fields = (
            'id',
            'user',
            'product',
            'order_item',
            'rating',
            'comment',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'id',
            'user',
            'product',
            'created_at',
            'updated_at',
        )

    def validate(self, attrs):
        if self.instance and 'order_item' in attrs:
            raise serializers.ValidationError({
                'order_item': 'The order item cannot be changed.'
            })

        return attrs
