from unittest.mock import patch

from django.core.cache import cache
from django.db import InterfaceError, OperationalError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.catalog.models import Initiative


@override_settings(DEBUG=False, PUBLIC_DEMO=False, CATALOG_WRITE_ENABLED=True)
class ErrorResponseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_missing_and_private_initiatives_have_the_same_response(self):
        author = User.objects.create_user("+79140006601")
        idea = Initiative.objects.create(author=author, title="Закрытая инициатива")
        private, missing = (
            self.client.get(reverse("catalog:detail", args=[pk])) for pk in (idea.pk, idea.pk + 1)
        )
        self.assertContains(private, "Страница не найдена", status_code=404)
        self.assertEqual(private.content, missing.content)
        self.assertNotContains(private, idea.title, status_code=404)
        self.assertEqual(private.headers["Cache-Control"], "no-store")

    def test_permission_and_csrf_responses_are_localized(self):
        url = reverse("accounts:register")
        with override_settings(PUBLIC_DEMO=True):
            response = self.client.get(url, HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {
            "code": "FORBIDDEN", "message": "Проверьте, под каким аккаунтом вы вошли.",
        })
        client = Client(enforce_csrf_checks=True)
        response = client.post(url, HTTP_ORIGIN="https://private-origin.invalid")
        self.assertContains(response, "Обновите страницу и отправьте форму ещё раз.", status_code=403)
        self.assertNotContains(response, "private-origin", status_code=403)

    def test_invalid_request_and_wrong_method_keep_http_semantics(self):
        with override_settings(DATA_UPLOAD_MAX_NUMBER_FIELDS=1):
            invalid = self.client.get(reverse("catalog:index"), {"q": "private-input", "territory": ""})
        self.assertContains(invalid, "Не удалось обработать запрос", status_code=400)
        self.assertNotContains(invalid, "private-input", status_code=400)

        length = self.client.generic(
            "POST", reverse("accounts:register"), CONTENT_LENGTH="malformed", HTTP_ACCEPT="application/json",
        )
        self.assertEqual(length.status_code, 400)
        self.assertEqual(length.json()["code"], "BAD_REQUEST")

        method = self.client.get(reverse("polls:vote", args=[1]), HTTP_ACCEPT="application/json")
        self.assertEqual(method.status_code, 405)
        self.assertEqual(method.json()["code"], "METHOD_NOT_ALLOWED")
        self.assertEqual(method.headers["Allow"], "POST")
        self.assertIn("Accept", method.headers["Vary"])

        large = self.client.post(
            reverse("accounts:register"), {"x": "a" * 65536}, HTTP_ACCEPT="application/json, text/html;q=0.5",
        )
        self.assertEqual(large.status_code, 413)
        self.assertEqual(large.json()["code"], "REQUEST_TOO_LARGE")

    def test_unexpected_error_is_generic_for_html_and_json(self):
        client = Client(raise_request_exception=False)
        url = reverse("catalog:index")
        with patch("apps.catalog.views.browse.card_rows", side_effect=ValueError("private-internal-detail")):
            html = client.get(url)
            api = client.get(url, HTTP_ACCEPT="application/json")
        self.assertContains(html, "Произошла ошибка", status_code=500)
        self.assertNotContains(html, "private-internal-detail", status_code=500)
        self.assertEqual(api.status_code, 500)
        self.assertEqual(api.json(), {"code": "SERVER_ERROR", "message": "Попробуйте ещё раз позже."})
        self.assertEqual(api.headers["Cache-Control"], "no-store")

    def test_database_failure_during_save_rolls_back(self):
        author = User.objects.create_user("+79140006602")
        self.client.force_login(author)
        with (
            patch(
                "apps.catalog.services.Photo.objects.bulk_create",
                side_effect=InterfaceError("private-db-detail"),
            ),
            patch("apps.accounts.context_processors.inbox", side_effect=AssertionError("unexpected context query")),
        ):
            response = self.client.post(reverse("catalog:create"), {
                "title": "Двор", "description": "Установить освещение", "territory": "gubinsky",
                "kind": Initiative.Kind.CONTEST,
                "latitude": 62, "longitude": 129,
            })
        self.assertContains(response, "Сервис временно недоступен", status_code=503)
        self.assertNotContains(response, "private-db-detail", status_code=503)
        self.assertEqual(response.headers["Retry-After"], "5")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertFalse(Initiative.objects.exists())

    def test_database_failure_before_view_also_returns_503(self):
        client = Client(raise_request_exception=False)
        with patch("config.limits.exhausted", side_effect=OperationalError("private-db-detail")):
            response = client.get(reverse("catalog:index"), HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "SERVICE_UNAVAILABLE")
        self.assertEqual(response.headers["Retry-After"], "5")
        self.assertNotContains(response, "private-db-detail", status_code=503)
