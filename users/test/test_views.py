from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken
from django.core.cache import cache
from users.models import User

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

class LoginViewTest(TestCase):
    def setUp(self):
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