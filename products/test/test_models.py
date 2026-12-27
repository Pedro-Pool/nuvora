from django.test import TestCase
from django.db import IntegrityError, transaction
from decimal import Decimal
from users.models import User
from stores.models import Store
from products.models import Product, Category


class ProductTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="salesman@email.com",
            first_name="salesman",
            last_name="silva",
            password="password132"
        )

        self.store = Store.objects.create(
            owner=self.user,
            name="My Store",
            description="Store test",
        )

    def test_01(self):
        """Test create product"""

        product = Product.objects.create(
            store=self.store,
            name="shirt",
            description="Shirt test",
            price=Decimal("85.99"),
            stock=10,
        )
        self.assertEqual(product.name, "shirt")
        self.assertEqual(product.price, Decimal("85.99"))
        self.assertEqual(product.stock, 10)
        self.assertTrue(product.is_active)

    def test_02(self):
        """Test product belongs to store"""

        product = Product.objects.create(
            store=self.store,
            name="shirt",
            price="85.99",
            stock=10,
        )
        self.assertEqual(product.store, self.store)
        self.assertIn(product, self.store.products.all())

    def test_03(self):
        """Test product description is optional"""

        product = Product.objects.create(
            store=self.store,
            name="shirt",
            price="85.99",
            stock=10,
        )
        self.assertEqual(product.description, "")

    def test_04(self):
        """A product can belong to a category"""

        user = User.objects.create_user(
            email="category@email.com",
            password="passwordSecurity",
            first_name="category",
            last_name="test",
        )
        store = Store.objects.create(
            owner=user,
            name="My Store test",
        )
        category = Category.objects.create(name="Electronics")

        product = Product.objects.create(
            store=store,
            category=category,
            name="headset",
            description="Headset test",
            price=Decimal("85.99"),
            stock=10,
        )
        self.assertEqual(product.category, category)
        self.assertIn(product, category.products.all())

    def test_05(self):
        """Test product price cannot be zero."""

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(
                    store=self.store,
                    name="Free shirt",
                    price=Decimal("0.00"),
                    stock=10,
                )

    def test_06(self):
        """Test product price cannot be negative."""

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(
                    store=self.store,
                    name="Negative price shirt",
                    price=Decimal("-10.00"),
                    stock=10,
                )

    def test_07(self):
        """Test product can have zero stock."""

        product = Product.objects.create(
            store=self.store,
            name="Out of Stock Shirt",
            price=Decimal("50.00"),
            stock=0,
        )

        self.assertEqual(product.stock, 0)

    def test_08(self):
        """Test product cannot have negative stock."""

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Product.objects.create(
                    store=self.store,
                    name="Invalid Stock Shirt",
                    price=Decimal("50.00"),
                    stock=-1,
                )

    def test_09(self):
        """Test deleting a store also deletes its products."""
        product = Product.objects.create(
            store=self.store,
            name="Cascade Product",
            price=Decimal("50.00"),
            stock=10,
        )

        product_id = product.id

        self.store.delete()

        self.assertFalse(
            Product.objects.filter(id=product_id).exists()
        )

class CategoryModelTest(TestCase):
    def test_01(self):
        """Test create category"""

        category = Category.objects.create(
            name="My Category",
            description="My Description",
        )
        self.assertEqual(category.name, "My Category")
        self.assertEqual(category.description, "My Description")
        self.assertIsNotNone(category.id)

    def test_02(self):
        """Test category name must be unique."""

        Category.objects.create(name="My Category")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Category.objects.create(name="My Category")

    def test_03(self):
        """The test category (str) returns the name"""

        category = Category.objects.create(name="Books")

        self.assertEqual(str(category), "Books")

    def test_04(self):
        """Test category cannot be deleted while products reference it."""
        user = User.objects.create_user(
            email="protect@email.com",
            first_name="protect",
            last_name="test",
            password="password132",
        )
        store = Store.objects.create(
            owner=user,
            name="Protect Store",
        )
        category = Category.objects.create(name="Protected Category")

        Product.objects.create(
            store=store,
            category=category,
            name="Protected Product",
            price=Decimal("50.00"),
            stock=10,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                category.delete()

        self.assertTrue(Category.objects.filter(pk=category.pk).exists())
