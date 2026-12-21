from django.test import TestCase
from django.urls import reverse

from users.models import User


class UserAdminTest(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser(
            email="admin@email.com",
            first_name="Admin",
            last_name="User",
            password="Admin!Senha#7392",
        )

        self.client.force_login(self.admin)

    def test_01(self):
        """Test admin can access user list."""

        url = reverse("admin:users_user_changelist")

        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)

    def test_02(self):
        """Test admin can create user with hashed password."""

        url = reverse("admin:users_user_add")

        response = self.client.post(
            url,
            {
                "email": "novo@email.com",
                "first_name": "Novo",
                "last_name": "Usuario",
                "password1": "Vento!Azul#7392",
                "password2": "Vento!Azul#7392",
                "is_active": "on",
                "is_staff": "",
                "is_superuser": "",
            },
        )

        self.assertEqual(response.status_code, 302)

        user = User.objects.get(email="novo@email.com")

        self.assertTrue(user.check_password("Vento!Azul#7392"))
        self.assertNotEqual(user.password, "Vento!Azul#7392")

    def test_03(self):
        """Test admin can edit user without changing password."""

        user = User.objects.create_user(
            email="usuario@email.com",
            first_name="Usuario",
            last_name="Antigo",
            password="Vento!Azul#7392",
        )

        original_password = user.password

        url = reverse(
            "admin:users_user_change",
            args=[user.pk],
        )

        response = self.client.post(
            url,
            {
                "email": "usuario@email.com",
                "first_name": "Usuario",
                "last_name": "Atualizado",
                "is_active": "on",
                "is_staff": "",
                "is_superuser": "",
                "groups": [],
                "user_permissions": [],
            },
        )

        self.assertEqual(response.status_code, 302)

        user.refresh_from_db()

        self.assertEqual(user.last_name, "Atualizado")
        self.assertEqual(user.password, original_password)
        self.assertTrue(user.check_password("Vento!Azul#7392"))