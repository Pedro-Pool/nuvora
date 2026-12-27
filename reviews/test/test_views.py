from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse
from django.db import IntegrityError

from rest_framework import status
from rest_framework.test import APIClient

from orders.models import Order, OrderItem
from products.models import Product, Store
from reviews.models import Review


User = get_user_model()


class ReviewListCreateViewTest(TestCase):
    def setUp(self):
        self.client = APIClient()

        self.user = User.objects.create_user(
            email='buyer@example.com',
            password='TestPassword123!',
            first_name='Buyer'
        )

        self.store_owner = User.objects.create_user(
            email='store@example.com',
            password='TestPassword123!',
        )

        self.store = Store.objects.create(
            owner=self.store_owner,
            name='Test Store',
        )

        self.product = Product.objects.create(
            store=self.store,
            name='Test Product',
            price=Decimal('100.00'),
            stock=10,
        )

        self.order = Order.objects.create(
            user=self.user,
            status=Order.Status.DELIVERED,
            total_amount=Decimal('100.00'),
        )

        self.order_item = OrderItem.objects.create(
            order=self.order,
            product=self.product,
            product_name=self.product.name,
            unit_price=Decimal('100.00'),
            quantity=1,
        )

        self.url = reverse('review-list-create')

    def test_01(self):
        """Create review success"""

        self.client.force_authenticate(user=self.user)

        data = {
            'order_item': self.order_item.id,
            'rating': 5,
            'comment': 'Excellent product!',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['user'], self.user.first_name)
        self.assertNotIn(self.user.email, str(response.data))
        self.assertEqual(Review.objects.count(), 1)

        review = Review.objects.get()

        self.assertEqual(review.user, self.user)
        self.assertEqual(review.product, self.product)
        self.assertEqual(review.order_item, self.order_item)
        self.assertEqual(review.rating, 5)
        self.assertEqual(review.comment, 'Excellent product!')

    def test_02(self):
        """Create review order not delivered"""

        self.client.force_authenticate(user=self.user)

        self.order.status = Order.Status.CONFIRMED
        self.order.save(update_fields=['status'])

        data = {
            'order_item': self.order_item.id,
            'rating': 5,
            'comment': 'Excellent product!',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('order_item', response.data)
        self.assertEqual(Review.objects.count(), 0)

    def test_03(self):
        """Create review without authentication"""

        data = {
            'order_item': self.order_item.id,
            'rating': 5,
            'comment': 'Excellent product!',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(Review.objects.count(), 0)

    def test_04(self):
        """Create review using another user's order item"""

        another_user = User.objects.create_user(
            email='another@example.com',
            password='TestPassword123!',
        )

        another_order = Order.objects.create(
            user=another_user,
            status=Order.Status.DELIVERED,
            total_amount=Decimal('100.00'),
        )

        another_order_item = OrderItem.objects.create(
            order=another_order,
            product=self.product,
            product_name=self.product.name,
            unit_price=Decimal('100.00'),
            quantity=1,
        )

        self.client.force_authenticate(user=self.user)

        data = {
            'order_item': another_order_item.id,
            'rating': 5,
            'comment': 'Excellent product!',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(Review.objects.count(), 0)

    def test_05(self):
        """Create duplicate review for the same product"""

        self.client.force_authenticate(user=self.user)

        Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='First review',
        )

        data = {
            'order_item': self.order_item.id,
            'rating': 4,
            'comment': 'Second review',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('product', response.data)
        self.assertEqual(Review.objects.count(), 1)

    def test_06(self):
        """Create review attempting to manipulate user and product"""

        self.client.force_authenticate(user=self.user)

        another_user = User.objects.create_user(
            email='another@example.com',
            password='TestPassword123!',
        )

        another_product = Product.objects.create(
            store=self.store,
            name='Another Product',
            price=Decimal('200.00'),
            stock=10,
        )

        data = {
            'order_item': self.order_item.id,
            'user': another_user.id,
            'product': another_product.id,
            'rating': 5,
            'comment': 'Excellent product!',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        review = Review.objects.get()

        self.assertEqual(review.user, self.user)
        self.assertEqual(review.product, self.product)
        self.assertNotEqual(review.user, another_user)
        self.assertNotEqual(review.product, another_product)

    def test_07(self):
        """List reviews without authentication"""

        Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)

    def test_08(self):
        """Filter reviews by product"""

        Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        response = self.client.get(
            self.url,
            {'product': self.product.id},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(
            response.data['results'][0]['product'],
            self.product.id,
        )

    def test_09(self):
        """Retrieve review without authentication"""

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        url = reverse('review-detail', kwargs={'pk': review.id})

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], review.id)

    def test_10(self):
        """Update own review"""

        self.client.force_authenticate(user=self.user)

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=3,
            comment='Regular product',
        )

        url = reverse('review-detail', kwargs={'pk': review.id})

        data = {
            'rating': 5,
            'comment': 'Excellent product!',
        }

        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        review.refresh_from_db()

        self.assertEqual(review.rating, 5)
        self.assertEqual(review.comment, 'Excellent product!')

    def test_11(self):
        """Prevent another user from updating review"""

        another_user = User.objects.create_user(
            email='another@example.com',
            password='TestPassword123!',
        )

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=3,
            comment='Regular product',
        )

        self.client.force_authenticate(user=another_user)

        url = reverse('review-detail', kwargs={'pk': review.id})

        data = {
            'rating': 1,
            'comment': 'Changed review',
        }

        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        review.refresh_from_db()

        self.assertEqual(review.rating, 3)
        self.assertEqual(review.comment, 'Regular product')

    def test_12(self):
        """Delete own review"""

        self.client.force_authenticate(user=self.user)

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        url = reverse('review-detail', kwargs={'pk': review.id})

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Review.objects.filter(pk=review.id).exists())

    def test_13(self):
        """Prevent another user from deleting review"""

        another_user = User.objects.create_user(
            email='another@example.com',
            password='TestPassword123!',
        )

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        self.client.force_authenticate(user=another_user)

        url = reverse('review-detail', kwargs={'pk': review.id})

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(Review.objects.filter(pk=review.id).exists())

    def test_14(self):
        """Prevent changing order item during review update"""

        self.client.force_authenticate(user=self.user)

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        another_order = Order.objects.create(
            user=self.user,
            status=Order.Status.DELIVERED,
            total_amount=Decimal('100.00'),
        )

        another_order_item = OrderItem.objects.create(
            order=another_order,
            product=self.product,
            product_name=self.product.name,
            unit_price=Decimal('100.00'),
            quantity=1,
        )

        url = reverse('review-detail', kwargs={'pk': review.id})

        data = {
            'order_item': another_order_item.id,
            'rating': 4,
        }

        response = self.client.patch(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('order_item', response.data)

        review.refresh_from_db()

        self.assertEqual(review.order_item, self.order_item)
        self.assertEqual(review.rating, 5)

    def test_15(self):
        """Reject review with rating below minimum"""

        self.client.force_authenticate(user=self.user)

        data = {
            'order_item': self.order_item.id,
            'rating': 0,
            'comment': 'Invalid rating',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Review.objects.count(), 0)

    def test_16(self):
        """Reject review with rating above maximum"""

        self.client.force_authenticate(user=self.user)

        data = {
            'order_item': self.order_item.id,
            'rating': 6,
            'comment': 'Invalid rating',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Review.objects.count(), 0)

    def test_17(self):
        """Reject invalid product ID in review filter"""

        response = self.client.get(
            self.url,
            {'product': 'invalid'},
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('product', response.data)

    def test_18(self):
        """Reject review creation without order item"""

        self.client.force_authenticate(user=self.user)

        data = {
            'rating': 5,
            'comment': 'Excellent product!',
        }

        response = self.client.post(self.url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('order_item', response.data)
        self.assertEqual(Review.objects.count(), 0)

    def test_19(self):
        """Allow superuser to access review admin"""

        admin_client = Client()

        superuser = User.objects.create_superuser(
            email='admin@example.com',
            password='TestPassword123!',
        )

        admin_client.force_login(superuser)

        response = admin_client.get(reverse('admin:index'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_20(self):
        """Prevent manual review creation through admin"""

        admin_client = Client()

        superuser = User.objects.create_superuser(
            email='admin@example.com',
            password='TestPassword123!',
        )

        admin_client.force_login(superuser)

        url = reverse('admin:reviews_review_add')

        response = admin_client.get(url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Review.objects.count(), 0)

    def test_21(self):
        """Prevent review deletion through admin"""

        admin_client = Client()

        superuser = User.objects.create_superuser(
            email='admin@example.com',
            password='TestPassword123!',
        )

        admin_client.force_login(superuser)

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        url = reverse(
            'admin:reviews_review_delete',
            kwargs={'object_id': review.id},
        )

        response = admin_client.get(url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Review.objects.filter(pk=review.id).exists())

    def test_22(self):
        """Ensure review fields are read-only in admin"""

        admin_client = Client()

        superuser = User.objects.create_superuser(
            email='admin@example.com',
            password='TestPassword123!',
        )

        admin_client.force_login(superuser)

        review = Review.objects.create(
            user=self.user,
            product=self.product,
            order_item=self.order_item,
            rating=5,
            comment='Excellent product!',
        )

        url = reverse(
            'admin:reviews_review_change',
            kwargs={'object_id': review.id},
        )

        response = admin_client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        readonly_fields = (
            'user',
            'product',
            'order_item',
            'rating',
            'comment',
            'created_at',
            'updated_at',
        )

        adminform = response.context['adminform']

        for field in readonly_fields:
            with self.subTest(field=field):
                self.assertIn(field, adminform.readonly_fields)
                self.assertNotIn(field, adminform.form.fields)

    def test_23(self):
        self.client.force_authenticate(user=self.user)

        data = {
            'order_item': self.order_item.pk,
            'rating': 4,
            'comment': 'Great product',
        }

        with patch(
                'reviews.views.ReviewSerializer.save',
                side_effect=IntegrityError,
        ), patch(
            'reviews.views.Review.objects.filter'
        ) as mock_filter:
            mock_filter.return_value.exists.side_effect = [False, True]

            response = self.client.post(self.url, data)

        self.assertEqual(response.status_code, 400)
        self.assertIn('product', response.data)
        self.assertEqual(
            str(response.data['product']),
            'You have already reviewed this product.',
        )

    def test_24(self):
        self.client.force_authenticate(user=self.user)

        data = {
            'order_item': self.order_item.pk,
            'rating': 4,
            'comment': 'Great product',
        }

        with patch(
                'reviews.views.ReviewSerializer.save',
                side_effect=IntegrityError,
        ), patch(
            'reviews.views.Review.objects.filter'
        ) as mock_filter:
            mock_filter.return_value.exists.return_value = False

            with self.assertRaises(IntegrityError):
                self.client.post(self.url, data)