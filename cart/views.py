from rest_framework import serializers, status
from rest_framework.generics import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from django.db import transaction

from cart.models import CartItem, Cart
from cart.serializers import CartSerializer
from products.models import Product


class _CartItemAddRequestSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    quantity = serializers.IntegerField(default=1, min_value=1)


class _CartItemUpdateRequestSerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1)


class CartView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = CartSerializer

    @extend_schema(responses={200: CartSerializer})
    def get(self, request):
        cart, _ = Cart.objects.get_or_create(user=request.user)
        serializer = CartSerializer(cart)
        return Response(serializer.data)

class CartItemAddView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=_CartItemAddRequestSerializer,
        responses={200: CartSerializer, 201: CartSerializer},
    )
    def post(self, request):
        product_id = request.data.get('product_id')
        quantity = request.data.get('quantity', 1)

        if product_id is None:
            return Response({'error': 'Product id is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            quantity = int(quantity)
        except (ValueError, TypeError):
            return Response({'error': 'Quantity must be an integer'}, status=status.HTTP_400_BAD_REQUEST)

        if quantity < 1:
            return Response({'error': 'Quantity must be greater than 0'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            cart, _ = Cart.objects.get_or_create(user=request.user)

            cart = Cart.objects.select_for_update().get(pk=cart.pk)

            try:
                product = Product.objects.select_for_update().get(pk=product_id, is_active=True, store__is_active=True)
            except Product.DoesNotExist:
                return Response({'error': 'Product not found or inactive'}, status=status.HTTP_404_NOT_FOUND)

            item, created = CartItem.objects.get_or_create(
                cart=cart,
                product=product,
                defaults={'quantity' : quantity}
            )

            if not created:
                item.quantity += quantity

            if item.quantity > product.stock:
                return Response({'error': 'Quantity exceeds stock'}, status=status.HTTP_400_BAD_REQUEST)

            if not created:
                item.save(update_fields=['quantity'])

            cart.save(update_fields=['updated_at'])

        return Response(
            CartSerializer(cart).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )

class CartItemDetailView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = CartSerializer

    @extend_schema(
        request=_CartItemUpdateRequestSerializer,
        responses={200: CartSerializer},
    )
    def patch(self, request, item_id):
        quantity = request.data.get('quantity')

        if quantity is None:
            return Response({'error': 'Quantity is required'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            quantity = int(quantity)
        except (ValueError, TypeError):
            return Response({'error': 'Quantity must be an integer'}, status=status.HTTP_400_BAD_REQUEST)

        if quantity < 1:
            return Response({'error': 'Quantity must be greater than 0'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            cart = get_object_or_404(
                Cart.objects.select_for_update(), user=request.user
            )
            item = get_object_or_404(CartItem.objects.select_for_update(), pk=item_id, cart=cart)

            try:
                product = Product.objects.select_for_update().get(
                    pk=item.product_id,
                    is_active=True,
                    store__is_active=True
                )
            except Product.DoesNotExist:
                return Response({'error': 'Product is not available'}, status=status.HTTP_400_BAD_REQUEST)

            if quantity > product.stock:
                return Response({'error': 'Quantity exceeds stock'}, status=status.HTTP_400_BAD_REQUEST)

            item.quantity = quantity
            item.save(update_fields=['quantity'])

            cart.save(update_fields=['updated_at'])

        return Response(CartSerializer(cart).data)

    @extend_schema(responses={204: serializers.Serializer})
    def delete(self, request, item_id):
        with transaction.atomic():
            cart = get_object_or_404(
                Cart.objects.select_for_update(), user=request.user
            )

            item = get_object_or_404(
                CartItem.objects.select_for_update(), pk=item_id, cart=cart
            )

            item.delete()

            cart.save(update_fields=['updated_at'])

        return Response(status=status.HTTP_204_NO_CONTENT)