from django.test import TestCase

from users.models import User

class UserManagerTests(TestCase):

    def test_01(self):
        """Test create user"""

        user = User.objects.create_user(
            email="pedro@email.com",
            password="password123",
            )

        self.assertEqual(user.email, "pedro@email.com")
        self.assertTrue(user.check_password("password123"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.is_active)

    def test_02(self):
        """Test create user with wrong password"""

        user = User.objects.create_user(
            email="pedro@email.com",
            password="password123",
        )
        self.assertFalse(user.check_password("password-wrong"))

    def test_03(self):
        """Test create superuser"""

        user = User.objects.create_superuser(
            email="admin@email.com",
            password="password123",
        )
        self.assertEqual(user.email, "admin@email.com")
        self.assertTrue(user.check_password("password123"))
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_active)

    def test_04(self):
        """Test create user without email."""

        with self.assertRaises(ValueError):
            User.objects.create_user(
                email="",
                password="password123"
            )

    def test_05(self):
        """Test create user without password."""

        with self.assertRaises(ValueError):
            User.objects.create_user(
                email="pedro@email.com",
                password=""
            )

    def test_06(self):
        """Test email is stripped before saving."""

        user = User.objects.create_user(
            email="  pedro@email.com  ",
            password="password123"
        )

        self.assertEqual(user.email, "pedro@email.com")

    def test_07(self):
        """Test superuser cannot be created without is_staff."""

        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email="admin@email.com",
                password="password123",
                is_staff=False
            )

    def test_08(self):
        """Test superuser cannot be created without is_superuser."""

        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email="admin@email.com",
                password="password123",
                is_superuser=False
            )