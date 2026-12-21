from django.test import TestCase

from users.models import User
from django.db import IntegrityError, transaction

class UserModelTest(TestCase):
    def test_01(self):
        """Test create user with email"""

        user = User.objects.create_user(
            email="pedro@email.com",
            password="password123",
        )

        self.assertEqual(user.email, "pedro@email.com")
        self.assertTrue(user.is_active)

    def test_02(self):
        """Test email is unique"""

        User.objects.create_user(
            email="pedro@email.com",
            password="password123",
        )
        with transaction.atomic():
            with self.assertRaises(IntegrityError):
                User.objects.create_user(
                email="pedro@email.com",
                password="password-wrong123",
                )