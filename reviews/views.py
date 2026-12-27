from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404

from rest_framework import generics
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated

from orders.models import Order, OrderItem
from .models import Review
from .serializers import ReviewSerializer


class ReviewListCreateView(generics.ListCreateAPIView):
    serializer_class = ReviewSerializer

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAuthenticated()]
        return [AllowAny()]

    def get_queryset(self):
        queryset = Review.objects.select_related(
            'user',
            'product',
            'order_item',
        ).order_by('-created_at')

        product_id = self.request.query_params.get('product')

        if product_id is not None:
            try:
                product_id = int(product_id)
                if product_id <= 0:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValidationError({
                    'product': 'Enter a valid product ID.'
                })

            queryset = queryset.filter(product_id=product_id)

        return queryset

    def perform_create(self, serializer):
        order_item_id = serializer.validated_data['order_item'].pk

        order_item = get_object_or_404(
            OrderItem.objects.select_related('order', 'product'),
            pk=order_item_id,
            order__user=self.request.user,
        )

        if order_item.order.status != Order.Status.DELIVERED:
            raise ValidationError({
                'order_item': 'You can only review products from delivered orders.'
            })

        if Review.objects.filter(
            user=self.request.user,
            product=order_item.product,
        ).exists():
            raise ValidationError({
                'product': 'You have already reviewed this product.'
            })

        try:
            with transaction.atomic():
                serializer.save(
                    user=self.request.user,
                    product=order_item.product,
                    order_item=order_item,
                )
        except IntegrityError:
            if Review.objects.filter(
                user=self.request.user,
                product=order_item.product,
            ).exists():
                raise ValidationError({
                    'product': 'You have already reviewed this product.'
                })
            raise


class ReviewDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ReviewSerializer
    http_method_names = ['get', 'patch', 'delete', 'head', 'options']

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_queryset(self):
        queryset = Review.objects.select_related(
            'user',
            'product',
            'order_item',
        )

        if self.request.method != 'GET':
            queryset = queryset.filter(user=self.request.user)

        return queryset
