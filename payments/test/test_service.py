from decimal import Decimal
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings
from config import settings
from payments.models import Payment
from payments.service import (
    AsaasError,
    AsaasConfigurationError,
    AsaasValidationError,
    AsaasRequestRejectedError,
    AsaasUnknownResultError,
    create_asaas_checkout,
    get_asaas_payment_by_checkout_session,
)

@override_settings(
    ASAAS_API_KEY="test_api_key",
    ASAAS_BASE_URL="https://api-sandbox.asaas.com/v3",
    ASAAS_SUCCESS_URL="http://localhost:8000/api/payments/checkout/success/",
    ASAAS_CANCEL_URL="http://localhost:8000/api/payments/checkout/canceled/",
    ASAAS_CHECKOUT_HOST="sandbox.asaas.com",
    ASAAS_EXCEPTION_URL=settings.ASAAS_EXPIRED_URL,
)
class CreateAsaasCheckoutTest(SimpleTestCase):
    def setUp(self):
        self.payment = Mock()
        self.payment.reference = 'test-payment=reference'
        self.payment.amount = Decimal("50.00")
        self.payment.Provider = Payment.Provider
        self.payment.provider = Payment.Provider.MANUAL
        self.payment.order.items.all.return_value = [
            Mock(
                product_name="Test Product",
                quantity=2,
                unit_price=Decimal("25.00"),
            )
        ]
    @patch('payments.service.requests.post')
    def test_01(self, mock_post):
        """Create checkout success"""

        mock_response = Mock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "id":"chk_test123",
            "link":"https://sandbox.asaas.com/checkout/test123",
        }
        mock_response.raise_for_status.return_value = None
        mock_post.return_value = mock_response

        result = create_asaas_checkout(payment=self.payment)

        self.assertEqual(result["checkout_id"], "chk_test123")
        self.assertEqual(result["checkout_url"], "https://sandbox.asaas.com/checkout/test123")

        self.payment.save.assert_not_called()

        __, kwargs = mock_post.call_args
        self.assertEqual(kwargs["json"]["billingTypes"], ["PIX", "CREDIT_CARD"])
        self.assertEqual(kwargs["json"]["items"][0]["value"], "25.00")
        self.assertEqual(kwargs["timeout"], 15)

    @patch('payments.service.requests.post')
    def test_02(self, mock_post):
        """HTTP 400 raises AsaasRequestRejectedError"""
        import requests

        mock_response = Mock()
        mock_response.status_code = 400
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "HTTP 400",
            response=mock_response
        )
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasRequestRejectedError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_03(self, mock_post):
        """invalid json raises asaas error"""

        mock_post.return_value.raise_for_status.return_value = None
        mock_post.return_value.json.side_effect = ValueError("invalid json")

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_04(self, mock_post):
        """missing checkout fields raises asaas error"""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "link": "https://example.com/checkout",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @override_settings(ASAAS_API_KEY="")
    def test_05(self):
        """missing api key raises asaas error"""

        with self.assertRaises(AsaasConfigurationError):
            create_asaas_checkout(self.payment)

    def test_06(self):
        """order without items raises asaas error"""

        self.payment.order.items.all.return_value = []

        with self.assertRaises(AsaasValidationError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_07(self, mock_post):
        """Connection error raises AsaasError."""
        import requests

        mock_post.side_effect = requests.ConnectionError("Connection failed")

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_08(self, mock_post):
        """Timeout raises AsaasError."""
        import requests

        mock_post.side_effect = requests.Timeout("Request timed out")

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_09(self, mock_post):
        """Missing checkout ID raises AsaasError."""
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "link": "https://example.com/checkout",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_10(self, mock_post):
        """Missing checkout link raises AsaasError."""
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "id": "chk_test123",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_11(self, mock_post):
        """Invalid checkout ID type raises AsaasError."""
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "id": 12345,
            "link": "https://example.com/checkout",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_12(self, mock_post):
        """Invalid checkout link type raises AsaasError."""
        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "id": "chk_test123",
            "link": 12345,
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_13(self, mock_post):
        """Reject checkout when items total differs from payment amount."""
        self.payment.amount = Decimal("60.00")

        with self.assertRaises(AsaasValidationError):
            create_asaas_checkout(self.payment)

        mock_post.assert_not_called()

    @patch('payments.service.requests.post')
    def test_14(self, mock_post):
        """Invalid response format raises AsaasError."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = []

        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

    @patch('payments.service.requests.post')
    def test_15(self, mock_post):
        """Reject checkout URL without HTTPS."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "id": "chk_test123",
            "link": "http://sandbox.asaas.com/checkout/test123",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

        self.payment.save.assert_not_called()

    @patch('payments.service.requests.post')
    def test_16(self, mock_post):
        """Reject checkout URL from an unexpected domain."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "id": "chk_test123",
            "link": "https://example.com/checkout/test123",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

        self.payment.save.assert_not_called()

    @patch('payments.service.requests.post')
    def test_17(self, mock_post):
        """Reject checkout URL without a valid domain."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "id": "chk_test123",
            "link": "https:///checkout/test123",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            create_asaas_checkout(self.payment)

        self.payment.save.assert_not_called()

    @override_settings(ASAAS_CHECKOUT_HOST="")
    @patch('payments.service.requests.post')
    def test_18_missing_checkout_host(self, mock_post):
        """Missing checkout host configuration raises AsaasError."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "id": "chk_test123",
            "link": "https://sandbox.asaas.com/checkout/test123",
        }
        mock_post.return_value = mock_response

        with self.assertRaises(AsaasConfigurationError):
            create_asaas_checkout(self.payment)

        mock_post.assert_not_called()
        self.payment.save.assert_not_called()


@override_settings(
    ASAAS_API_KEY="test_api_key",
    ASAAS_BASE_URL="https://api-sandbox.asaas.com/v3",
)
class GetAsaasPaymentByCheckoutSessionTest(SimpleTestCase):

    def setUp(self):
        self.checkout_id = "checkout_test123"

        self.asaas_payment = {
            "object": "payment",
            "id": "pay_test123",
            "checkoutSession": self.checkout_id,
            "value": 50.00,
            "status": "CONFIRMED",
        }

        self.response_data = {
            "object": "list",
            "hasMore": False,
            "totalCount": 1,
            "limit": 10,
            "offset": 0,
            "data": [self.asaas_payment],
        }

    @patch("payments.service.requests.get")
    def test_01(self, mock_get):
        """Successfully retrieves payment by checkout session."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = self.response_data
        mock_get.return_value = mock_response

        result = get_asaas_payment_by_checkout_session(self.checkout_id)

        self.assertEqual(result, self.asaas_payment)

        _, kwargs = mock_get.call_args

        self.assertEqual(
            kwargs["params"],
            {"checkoutSession": self.checkout_id},
        )
        self.assertEqual(kwargs["timeout"], 15)
        self.assertEqual(
            kwargs["headers"]["access_token"],
            "test_api_key",
        )

    @override_settings(ASAAS_API_KEY="")
    @patch("payments.service.requests.get")
    def test_02(self, mock_get):
        """Missing API key raises configuration error."""

        with self.assertRaises(AsaasConfigurationError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

        mock_get.assert_not_called()

    def test_03(self):
        """Empty checkout ID raises validation error."""

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session("")

    def test_04(self):
        """Invalid checkout ID type raises validation error."""

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session(12345)

    @patch("payments.service.requests.get")
    def test_05(self, mock_get):
        """HTTP 400 raises request rejected error."""

        import requests

        mock_response = Mock()
        mock_response.status_code = 400
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "HTTP 400",
            response=mock_response,
        )
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasRequestRejectedError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_06(self, mock_get):
        """HTTP 500 raises unknown result error."""

        import requests

        mock_response = Mock()
        mock_response.status_code = 500
        mock_response.raise_for_status.side_effect = requests.HTTPError(
            "HTTP 500",
            response=mock_response,
        )
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_07(self, mock_get):
        """Connection error raises unknown result error."""

        import requests

        mock_get.side_effect = requests.ConnectionError(
            "Connection failed"
        )

        with self.assertRaises(AsaasUnknownResultError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_08(self, mock_get):
        """Timeout raises unknown result error."""

        import requests

        mock_get.side_effect = requests.Timeout("Request timed out")

        with self.assertRaises(AsaasUnknownResultError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_09(self, mock_get):
        """Invalid JSON raises unknown result error."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.side_effect = ValueError("Invalid JSON")
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_10(self, mock_get):
        """Non-dictionary response raises unknown result error."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = []
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_11(self, mock_get):
        """Invalid payment list raises validation error."""

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = {
            "totalCount": 1,
            "data": {},
        }
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_12(self, mock_get):
        """Invalid total count raises validation error."""

        response_data = self.response_data.copy()
        response_data["totalCount"] = "1"

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = response_data
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_13(self, mock_get):
        """Zero payments raises unknown result error."""

        response_data = {
            "totalCount": 0,
            "data": [],
        }

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = response_data
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasUnknownResultError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_14(self, mock_get):
        """Multiple payments raise validation error."""

        response_data = {
            "totalCount": 2,
            "data": [
                self.asaas_payment,
                self.asaas_payment.copy(),
            ],
        }

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = response_data
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_15(self, mock_get):
        """Invalid payment object raises validation error."""

        response_data = {
            "totalCount": 1,
            "data": ["invalid payment"],
        }

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = response_data
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_16(self, mock_get):
        """Mismatched checkout session raises validation error."""

        payment = self.asaas_payment.copy()
        payment["checkoutSession"] = "another_checkout"

        response_data = {
            "totalCount": 1,
            "data": [payment],
        }

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = response_data
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

    @patch("payments.service.requests.get")
    def test_17(self, mock_get):
        """Missing payment ID raises validation error."""

        payment = self.asaas_payment.copy()
        payment["id"] = ""

        response_data = {
            "totalCount": 1,
            "data": [payment],
        }

        mock_response = Mock()
        mock_response.raise_for_status.return_value = None
        mock_response.json.return_value = response_data
        mock_get.return_value = mock_response

        with self.assertRaises(AsaasValidationError):
            get_asaas_payment_by_checkout_session(self.checkout_id)

