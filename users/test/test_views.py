from django.test import TestCase
from django.contrib.auth.tokens import default_token_generator
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken
from django.core.cache import cache
from users.models import User
from django.core import mail
from unittest.mock import patch

class RegisterViewTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.url = "/api/auth/register/"

    def test_01(self):
        """Test register user successfully"""

        data = {
            "email": "pedro@email.com",
            "first_name": "pedro",
            "last_name": "Silva",
            "password": "Vento!Azul#7392",
        }

        response = self.client.post(self.url, data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(User.objects.filter(email="pedro@email.com").exists())

        user = User.objects.get(email="pedro@email.com")

        self.assertTrue(user.check_password("Vento!Azul#7392"))
        self.assertNotEqual(user.password, "Vento!Azul#7392")

    def test_02(self):
        """Test register user wit invalid email"""

        data = {
            "email": "email-invalid",
            "first_name": "pedro",
            "last_name": "Silva",
            "password": "password123",
        }

        response = self.client.post(self.url, data, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(email="email-invalid").exists())

    def test_03(self):
        """Test register user with short password"""

        data = {
            "email": "pedro@email.com",
            "first_name": "pedro",
            "last_name": "Silva",
            "password": "123",
        }

        response = self.client.post(self.url, data, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(email="pedro@email.com").exists())

    def test_04(self):
        """Test welcome email is sent after successful registration"""

        data = {
            "email": "pedro@email.com",
            "first_name": "Pedro",
            "last_name": "Silva",
            "password": "Vento!Azul#7392",
        }

        response = self.client.post(self.url, data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        self.assertEqual(len(mail.outbox), 1)

        email = mail.outbox[0]

        self.assertEqual(email.subject, "Welcome to Nuvora!")
        self.assertEqual(email.to, ["pedro@email.com"])
        self.assertIn("Pedro", email.body)
        self.assertIn("Your Nuvora account has been successfully created", email.body)

    @patch("users.views.send_mail", side_effect=Exception("SMTP unavailable"))
    def test_05(self, mock_send_mail):
        """Test registration succeeds even when welcome email fails"""

        data = {
            "email": "pedro@email.com",
            "first_name": "Pedro",
            "last_name": "Silva",
            "password": "Vento!Azul#7392",
        }

        response = self.client.post(self.url, data, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(User.objects.filter(email="pedro@email.com").exists())
        mock_send_mail.assert_called_once()

    def test_06(self):
        """Test registration with an already registered email."""

        User.objects.create_user(
            email="pedro@email.com",
            first_name="Pedro",
            last_name="Silva",
            password="Vento!Azul#7392",
        )

        data = {
            "email": "pedro@email.com",
            "first_name": "Pedro",
            "last_name": "Silva",
            "password": "Vento!Azul#7392",
        }

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(
            User.objects.filter(email="pedro@email.com").count(),
            1,
        )

class LoginViewTest(TestCase):
    def setUp(self):
        cache.clear()

        self.client = APIClient()
        self.url = "/api/auth/login/"

        User.objects.create_user(
            email="pedro@email.com",
            first_name="pedro",
            last_name="Silva",
            password="password123",
        )

    def test_01(self):
        """Test login returns tokens"""

        response = self.client.post(
            self.url,
            {
                "email": "pedro@email.com",
                "password": "password123",
            },
            format="json"
        )

        response_data = response.json()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response_data)
        self.assertIn("refresh", response_data)

    def test_02(self):
        """Test login with wrong password"""

        response = self.client.post(
            self.url, {
                "email": "pedro@email.com",
                "password": "password_wrong",
            }, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_03(self):
        """Test login with inactive user is rejected."""

        self.user = User.objects.get(email="pedro@email.com")
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])

        response = self.client.post(
            self.url,
            {
                "email": "pedro@email.com",
                "password": "password123",
            },
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

        self.assertNotIn("access", response.data)
        self.assertNotIn("refresh", response.data)

    def test_04(self):
        """Test login throttle after five attempts."""

        for _ in range(5):
            response = self.client.post(
                self.url,
                {
                    "email": "pedro@email.com",
                    "password": "wrong_password",
                },
                format="json",
            )

            self.assertEqual(
                response.status_code,
                status.HTTP_401_UNAUTHORIZED,
            )

        response = self.client.post(
            self.url,
            {
                "email": "pedro@email.com",
                "password": "password123",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_429_TOO_MANY_REQUESTS,
        )

class RefreshTokenViewTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = "/api/auth/refresh/"
        user = User.objects.create_user(
            email="pedro@email.com",
            first_name="Pedro",
            last_name="Silva",
            password="password123",
        )

        self.refresh_token = str(RefreshToken.for_user(user))

    def test_01(self):
        """Test refresh token successfully rotates tokens."""

        response = self.client.post(
            self.url,
            {"refresh": self.refresh_token},
            format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

        self.assertNotEqual(
            response.data["refresh"],
            self.refresh_token
        )

    def test_02(self):
        """Test refresh token invalid"""

        response = self.client.post(
            self.url,
            {"refresh": "invalid token"},
            format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_03(self):
        """Test refresh token is rejected for inactive user."""

        user = User.objects.get(email="pedro@email.com")
        user.is_active = False
        user.save(update_fields=["is_active"])

        response = self.client.post(
            self.url,
            {"refresh": self.refresh_token},
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

    def test_04(self):
        """Test old refresh token cannot be reused after rotation."""

        first_response = self.client.post(
            self.url,
            {"refresh": self.refresh_token},
            format="json"
        )

        self.assertEqual(
            first_response.status_code,
            status.HTTP_200_OK
        )

        second_response = self.client.post(
            self.url,
            {"refresh": self.refresh_token},
            format="json"
        )

        self.assertEqual(
            second_response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

class MeViewTest(TestCase):
    def setUp(self):
        self.client = APIClient()

        self.user = User.objects.create_user(
            email="pedro@email.com",
            first_name="Pedro",
            last_name="Silva",
            password="password123",
        )

        refresh = RefreshToken.for_user(self.user)
        self.access_token = str(refresh.access_token)

        self.url = "/api/users/me/"

    def test_01(self):
        """Test authenticated user can access"""

        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self.access_token}"
        )
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["email"], "pedro@email.com")
        self.assertEqual(response.data["first_name"], "Pedro")
        self.assertEqual(response.data["last_name"], "Silva")

    def test_02(self):
        """Test unauthenticated user cannot access me"""

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_03(self):
        """Test inactive user cannot access me with an existing token."""

        self.user.is_active = False
        self.user.save(update_fields=["is_active"])

        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self.access_token}"
        )

        response = self.client.get(self.url)

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

    def test_04(self):
        """Test invalid access token is rejected."""

        self.client.credentials(
            HTTP_AUTHORIZATION="Bearer invalid.token.value"
        )

        response = self.client.get(self.url)

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

class LogoutViewTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.url = "/api/auth/logout/"
        self.refresh_url = "/api/auth/refresh/"

        self.user = User.objects.create_user(
            email="pedro@email.com",
            first_name="Pedro",
            last_name="Silva",
            password="password123",
        )

        self.other_user = User.objects.create_user(
            email="outro@email.com",
            first_name="Outro",
            last_name="Usuario",
            password="password123",
        )

        refresh = RefreshToken.for_user(self.user)
        self.refresh_token = str(refresh)
        self.access_token = str(refresh.access_token)

        self.other_refresh_token = str(
            RefreshToken.for_user(self.other_user)
        )

        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {self.access_token}"
        )

    def test_01(self):
        """Test logout successfully blacklists refresh token."""

        response = self.client.post(
            self.url,
            {"refresh": self.refresh_token},
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_205_RESET_CONTENT
        )

        refresh_response = self.client.post(
            self.refresh_url,
            {"refresh": self.refresh_token},
            format="json"
        )

        self.assertEqual(
            refresh_response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

    def test_02(self):
        """Test logout without refresh token."""

        response = self.client.post(
            self.url,
            {},
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST
        )

    def test_03(self):
        """Test logout with invalid refresh token."""

        response = self.client.post(
            self.url,
            {"refresh": "invalid token"},
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST
        )

    def test_04(self):
        """Test user cannot revoke another user's refresh token."""

        response = self.client.post(
            self.url,
            {"refresh": self.other_refresh_token},
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN
        )

        # The other user's refresh token must remain usable.
        refresh_response = self.client.post(
            self.refresh_url,
            {"refresh": self.other_refresh_token},
            format="json"
        )

        self.assertEqual(
            refresh_response.status_code,
            status.HTTP_200_OK
        )

    def test_05(self):
        """Test unauthenticated user cannot logout"""

        self.client.credentials()

        response = self.client.post(
            self.url,
            {"refresh": self.refresh_token},
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

    def test_06(self):
        """Test logout with access token instead of refresh token."""

        response = self.client.post(
            self.url,
            {"refresh": self.access_token},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_07(self):
        """Test logout with expired refresh token."""

        from datetime import timedelta
        from rest_framework_simplejwt.tokens import RefreshToken

        expired_refresh = RefreshToken.for_user(self.user)
        expired_refresh.set_exp(lifetime=timedelta(seconds=-1))

        response = self.client.post(
            self.url,
            {"refresh": str(expired_refresh)},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

class LoginThrottleTest(TestCase):

    def setUp(self):
        cache.clear()

        self.client = APIClient()
        self.url = "/api/auth/login/"

        User.objects.create_user(
            email="pedro@email.com",
            first_name="Pedro",
            last_name="Silva",
            password="password123",
        )

        self.data = {
            "email": "pedro@email.com",
            "password": "wrong_password",
        }

    def tearDown(self):
        cache.clear()

    def test_01(self):
        """Test login allows five attempts and blocks the sixth."""

        for attempt in range(5):
            response = self.client.post(
                self.url,
                self.data,
                format="json"
            )

            self.assertEqual(
                response.status_code,
                status.HTTP_401_UNAUTHORIZED,
                msg=f"Attempt {attempt + 1} should be allowed."
            )

        response = self.client.post(
            self.url,
            self.data,
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_429_TOO_MANY_REQUESTS
        )

    def test_02(self):
        """Test login attempts are allowed again after throttle expiration."""

        for _ in range(5):
            self.client.post(
                self.url,
                self.data,
                format="json"
            )

        blocked_response = self.client.post(
            self.url,
            self.data,
            format="json"
        )

        self.assertEqual(
            blocked_response.status_code,
            status.HTTP_429_TOO_MANY_REQUESTS
        )

        cache.clear()

        response = self.client.post(
            self.url,
            self.data,
            format="json"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED
        )

class PasswordResetConfirmViewTest(TestCase):

    def setUp(self):
        cache.clear()

        self.client = APIClient()
        self.url = "/api/auth/password-reset/confirm/"

        self.user = User.objects.create_user(
            email="pedro@email.com",
            first_name="Pedro",
            last_name="Silva",
            password="SenhaAntiga!7392",
        )

        self.uid = urlsafe_base64_encode(
            force_bytes(self.user.pk)
        )

        self.token = default_token_generator.make_token(self.user)

        self.data = {
            "uid": self.uid,
            "token": self.token,
            "new_password": "Nuvora!NovaSenha2026",
        }

    def test_01(self):
        """Test password reset successfully."""

        response = self.client.post(
            self.url,
            self.data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.user.refresh_from_db()

        self.assertTrue(
            self.user.check_password("Nuvora!NovaSenha2026")
        )

    def test_02(self):
        """Test password reset with invalid token."""

        data = self.data.copy()
        data["token"] = "invalid-token"

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.user.refresh_from_db()

        self.assertTrue(
            self.user.check_password("SenhaAntiga!7392")
        )

    def test_03(self):
        """Test password reset token cannot be reused."""

        first_response = self.client.post(
            self.url,
            self.data,
            format="json",
        )

        self.assertEqual(
            first_response.status_code,
            status.HTTP_200_OK,
        )

        second_response = self.client.post(
            self.url,
            self.data,
            format="json",
        )

        self.assertEqual(
            second_response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_04(self):
        """Test password reset with invalid UID."""

        data = self.data.copy()
        data["uid"] = "invalid-uid"

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_05(self):
        """Test password reset with weak password."""

        data = self.data.copy()
        data["new_password"] = "123"

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.user.refresh_from_db()

        self.assertTrue(
            self.user.check_password("SenhaAntiga!7392")
        )

    def test_06(self):
        """Test password reset with missing UID."""

        data = self.data.copy()
        data.pop("uid")

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_07(self):
        """Test password reset with missing new password."""

        data = self.data.copy()
        data.pop("new_password")

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_08(self):
        """Test password reset with expired token."""

        with patch(
                'users.views.default_token_generator.check_token',
                return_value=False,
        ):
            response = self.client.post(
                self.url,
                self.data,
                format="json",
            )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.user.refresh_from_db()

        self.assertTrue(
            self.user.check_password("SenhaAntiga!7392")
        )

    def test_09(self):
        """Test password reset with malformed UID."""

        data = self.data.copy()
        data['uid'] = '%%%invalid-base64%%%'

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.user.refresh_from_db()

        self.assertTrue(
            self.user.check_password("SenhaAntiga!7392")
        )

    def test_10(self):
        """Test password reset without token."""

        data = self.data.copy()
        data.pop('token')

        response = self.client.post(
            self.url,
            data,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.user.refresh_from_db()

        self.assertTrue(
            self.user.check_password("SenhaAntiga!7392")
        )

    def test_11(self):
        """Test password reset confirmation throttle."""

        data = self.data.copy()
        data['token'] = 'invalid-token'

        for _ in range(5):
            response = self.client.post(
                self.url,
                data,
                format='json',
            )

            self.assertEqual(
                response.status_code,
                status.HTTP_400_BAD_REQUEST,
            )

        response = self.client.post(
            self.url,
            data,
            format='json',
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_429_TOO_MANY_REQUESTS,
        )

class PasswordResetRequestViewTest(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.url = '/api/auth/password-reset/'

        self.user = User.objects.create_user(
            email='pedro@email.com',
            password='SenhaAntiga!7392',
            first_name='Pedro',
            last_name='Silva',
        )

        self.data = {
            'email': 'pedro@email.com',
        }

        cache.clear()

    def test_01(self):
        """Test password reset request with registered email."""

        response = self.client.post(
            self.url,
            self.data,
            format='json',
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.assertEqual(
            len(mail.outbox),
            1,
        )

        self.assertEqual(
            mail.outbox[0].to,
            ['pedro@email.com'],
        )

        self.assertEqual(
            mail.outbox[0].subject,
            'Nuvora - Password Reset',
        )

    def test_02(self):
        """Test password reset request with unregistered email."""

        data = {'email': 'unknown@email.com'}

        response = self.client.post(
            self.url,
            data,
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

    def test_03(self):
        """Test password reset request with uppercase email."""

        data = {'email': 'PEDRO@EMAIL.COM'}

        response = self.client.post(
            self.url,
            data,
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)

    def test_04(self):
        """Test password reset request with invalid email."""

        data = {'email': 'invalid-email'}

        response = self.client.post(
            self.url,
            data,
            format='json',
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(len(mail.outbox), 0)

    def test_05(self):
        """Test password reset request without email."""

        data = {}

        response = self.client.post(
            self.url,
            data,
            format='json',
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(len(mail.outbox), 0)

    def test_06(self):
        """Test password reset request with empty email."""

        data = {'email': ''}

        response = self.client.post(
            self.url,
            data,
            format='json',
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertEqual(len(mail.outbox), 0)

    def test_07(self):
        """Test password reset request throttle."""

        data = {'email': 'pedro@email.com'}

        for _ in range(3):
            response = self.client.post(
                self.url,
                data,
                format='json',
            )

            self.assertEqual(
                response.status_code,
                status.HTTP_200_OK,
            )

        response = self.client.post(
            self.url,
            data,
            format='json',
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_429_TOO_MANY_REQUESTS,
        )

    def test_08(self):
        """Test password reset request when email sending fails silently."""

        with patch(
            'users.views.send_mail',
            return_value=0,
        ):
            response = self.client.post(
                self.url,
                self.data,
                format='json',
            )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

    def test_09(self):
        """Test password reset email content."""

        response = self.client.post(
            self.url,
            self.data,
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)

        email = mail.outbox[0]

        self.assertIn('UID:', email.body)
        self.assertIn('Token:', email.body)
        self.assertIn('expires in 1 hour', email.body)

        self.assertEqual(email.to, [self.user.email])

    def test_10(self):
        """Test identical responses for registered and unregistered emails."""

        registered_response = self.client.post(
            self.url,
            {'email': 'pedro@email.com'},
            format='json',
        )

        unregistered_response = self.client.post(
            self.url,
            {'email': 'unknown@email.com'},
            format='json',
        )

        self.assertEqual(
            registered_response.status_code,
            unregistered_response.status_code,
        )

        self.assertEqual(
            registered_response.data,
            unregistered_response.data,
        )

        self.assertEqual(len(mail.outbox), 1)

    def test_11(self):
        """Test password reset request when email sending fails."""

        with patch(
                'users.views.send_mail',
                side_effect=Exception('SMTP unavailable'),
        ):
            response = self.client.post(
                self.url,
                self.data,
                format='json',
            )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.assertEqual(
            response.data,
            {
                'message': (
                    'If the email is registered, you will receive '
                    'password reset instructions.'
                )
            },
        )