import os
from base64 import b64encode
from runpy import run_path
from unittest.mock import patch

import django.conf.locale
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.catalog.models import Initiative
from apps.testing import fixtures

TUNNEL_HOST = "demo-fixture.trycloudflare.com"
TUNNEL_ORIGIN = f"https://{TUNNEL_HOST}"
TRUSTED_ORIGIN = "https://forms.example.org"
DEPLOYMENT_ENV = {
    "DJANGO_SECRET_KEY": "test-key",
    "POSTGRES_PASSWORD": "test-password",
    "DJANGO_DEBUG": "0",
    "PUBLIC_DEMO": "1",
    "DJANGO_ALLOWED_HOSTS": TUNNEL_HOST,
    "DJANGO_CSRF_TRUSTED_ORIGINS": TUNNEL_ORIGIN,
    "DJANGO_TRUST_PROXY_HTTPS": "1",
    "DJANGO_PASSWORD_RESET_ORIGIN": "http://localhost:8000",
    "CATALOG_WRITE_ENABLED": "1",
    "POLLS_WRITE_ENABLED": "1",
    "AI_BACKEND": "local",
}


def load_settings(**overrides):
    with (
        patch.dict(os.environ, DEPLOYMENT_ENV | overrides, clear=True),
        patch("dotenv.load_dotenv"),
        patch.object(django.conf.locale, "LANG_INFO", django.conf.locale.LANG_INFO),
    ):
        return run_path(str(settings.BASE_DIR / "config" / "settings.py"))


class TunnelSettingsTests(SimpleTestCase):
    def test_exact_environment_lists_and_public_demo_settings(self):
        config = load_settings(
            DJANGO_ALLOWED_HOSTS=f"  {TUNNEL_HOST.upper()}, localhost , ",
            DJANGO_CSRF_TRUSTED_ORIGINS=f" {TUNNEL_ORIGIN} , https://FORMS.example.org:443, https://localhost:8443 ",
        )
        self.assertEqual(config["ALLOWED_HOSTS"], [TUNNEL_HOST, "localhost"])
        self.assertEqual(config["CSRF_TRUSTED_ORIGINS"], [TUNNEL_ORIGIN, TRUSTED_ORIGIN, "https://localhost:8443"])
        self.assertEqual(config["SECURE_PROXY_SSL_HEADER"], ("HTTP_X_FORWARDED_PROTO", "https"))
        for key in ("SECURE_SSL_REDIRECT", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "PUBLIC_DEMO"):
            self.assertTrue(config[key])
        for key in ("DEBUG", "USE_X_FORWARDED_HOST", "CATALOG_WRITE_ENABLED", "POLLS_WRITE_ENABLED"):
            self.assertFalse(config[key])
        self.assertGreater(config["SECURE_HSTS_SECONDS"], 0)
        self.assertEqual(config["AI_BACKEND"], "off")
        self.assertEqual(config["PASSWORD_RESET_ORIGIN"], "")

    def test_debug_local_configuration_needs_neither_proxy_nor_trusted_origins(self):
        config = load_settings(
            DJANGO_DEBUG="1", PUBLIC_DEMO="0", DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1",
            DJANGO_CSRF_TRUSTED_ORIGINS="", DJANGO_TRUST_PROXY_HTTPS="0",
        )
        self.assertEqual(config["CSRF_TRUSTED_ORIGINS"], [])
        self.assertIsNone(config["SECURE_PROXY_SSL_HEADER"])
        self.assertEqual(config["PASSWORD_RESET_ORIGIN"], "http://localhost:8000")

    def test_local_configuration_enables_write_features_and_demo_suggestion(self):
        config = load_settings(
            DJANGO_DEBUG="1", PUBLIC_DEMO="0", DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1",
            DJANGO_CSRF_TRUSTED_ORIGINS="", DJANGO_TRUST_PROXY_HTTPS="0", AI_BACKEND="example",
        )
        self.assertFalse(config["PUBLIC_DEMO"])
        self.assertTrue(config["CATALOG_WRITE_ENABLED"])
        self.assertTrue(config["POLLS_WRITE_ENABLED"])
        self.assertEqual(config["AI_BACKEND"], "example")

    def test_rejects_broad_host_lists(self):
        for hosts in ("*", ".trycloudflare.com", "*.trycloudflare.com", f"{TUNNEL_HOST},.com"):
            with self.subTest(hosts=hosts), self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_ALLOWED_HOSTS"):
                load_settings(DJANGO_ALLOWED_HOSTS=hosts)

    def test_rejects_invalid_trusted_origins(self):
        for origin in (
            TUNNEL_HOST, "http://forms.example.org", f"{TUNNEL_ORIGIN}/", f"{TUNNEL_ORIGIN}?",
            "https://*.trycloudflare.com", "https://user@forms.example.org", "https://forms.example.org:65536",
        ):
            with self.subTest(origin=origin), self.assertRaisesMessage(
                ImproperlyConfigured, "DJANGO_CSRF_TRUSTED_ORIGINS",
            ):
                load_settings(DJANGO_CSRF_TRUSTED_ORIGINS=origin)

    def test_tunnel_requires_proxy_and_current_origin(self):
        for changes in ({"DJANGO_DEBUG": "1"}, {"DJANGO_TRUST_PROXY_HTTPS": "0"}):
            with self.subTest(changes=changes), self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_DEBUG=0"):
                load_settings(**changes)
        with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_CSRF_TRUSTED_ORIGINS"):
            load_settings(DJANGO_CSRF_TRUSTED_ORIGINS=TRUSTED_ORIGIN)

    def test_writable_tunnel_requires_access_password(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_TUNNEL_ACCESS_PASSWORD"):
            load_settings(PUBLIC_DEMO="0")

        config = load_settings(
            PUBLIC_DEMO="0", DJANGO_TUNNEL_ACCESS_PASSWORD="test-access", DJANGO_PASSWORD_RESET_ORIGIN="",
        )
        self.assertTrue(config["CATALOG_WRITE_ENABLED"])
        self.assertTrue(config["POLLS_WRITE_ENABLED"])
        self.assertEqual(config["TUNNEL_ACCESS_PASSWORD"], "test-access")
        self.assertEqual(config["AI_BACKEND"], "local")


class TunnelRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        with override_settings(POLLS_WRITE_ENABLED=True):
            cls.organizer, cls.idea, cls.round = fixtures()
        cls.moderator = User.objects.create_user("+79140006801", role=Role.MODERATOR)
        cls.password = "Test-tunnel-credential-49"
        cls.resident = User.objects.create_user("+79140006802", cls.password)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        config = load_settings(DJANGO_CSRF_TRUSTED_ORIGINS=f"{TUNNEL_ORIGIN},{TRUSTED_ORIGIN}")
        keys = (
            "DEBUG", "ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "SECURE_PROXY_SSL_HEADER", "USE_X_FORWARDED_HOST",
            "SECURE_SSL_REDIRECT", "SECURE_HSTS_SECONDS", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE",
            "PUBLIC_DEMO", "CATALOG_WRITE_ENABLED", "POLLS_WRITE_ENABLED", "AI_BACKEND",
        )
        self.enterContext(override_settings(**{key: config[key] for key in keys}))
        self.proxy = {"HTTP_HOST": TUNNEL_HOST, "HTTP_X_FORWARDED_PROTO": "https"}

    def test_https_is_recognized_from_proxy_and_unlisted_hosts_are_rejected(self):
        url = reverse("accounts:login")
        https = self.client.get(url, **self.proxy)
        self.assertEqual(https.status_code, 200)
        self.assertTrue(https.wsgi_request.is_secure())
        self.assertEqual(https["Strict-Transport-Security"], "max-age=31536000")
        http = self.client.get(url, HTTP_HOST=TUNNEL_HOST, HTTP_X_FORWARDED_PROTO="http")
        self.assertRedirects(http, TUNNEL_ORIGIN + url, status_code=301, fetch_redirect_response=False)
        self.assertNotIn("Strict-Transport-Security", http)
        for host in ("another-tunnel.trycloudflare.com", "unlisted.example.org"):
            with self.subTest(host=host):
                response = self.client.get(
                    url, HTTP_HOST=host, HTTP_X_FORWARDED_PROTO="https", HTTP_X_FORWARDED_HOST=TUNNEL_HOST,
                )
                self.assertEqual(response.status_code, 400)

    def test_csrf_requires_token_and_valid_origin_then_sets_secure_host_only_cookies(self):
        browser = Client(enforce_csrf_checks=True)
        url = reverse("accounts:login")
        page = browser.get(url, **self.proxy)
        token = str(page.context["csrf_token"])
        credentials = {"username": self.resident.phone, "password": self.password}
        no_token = browser.post(url, credentials, HTTP_ORIGIN=TUNNEL_ORIGIN, **self.proxy)
        self.assertEqual(no_token.status_code, 403)
        data = credentials | {"csrfmiddlewaretoken": token}
        wrong_origin = browser.post(url, data, HTTP_ORIGIN="https://another-tunnel.trycloudflare.com", **self.proxy)
        self.assertEqual(wrong_origin.status_code, 403)
        accepted = browser.post(url, data, HTTP_ORIGIN=TRUSTED_ORIGIN, **self.proxy)
        self.assertEqual(accepted.status_code, 302)
        self.assertEqual(accepted.url, reverse("accounts:profile"))
        for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
            cookie = accepted.cookies[name]
            self.assertTrue(cookie["secure"])
            self.assertTrue(cookie["httponly"])
            self.assertEqual(cookie["samesite"], "Lax")
            self.assertEqual(cookie["domain"], "")
        self.assertEqual(browser.get(reverse("accounts:profile"), **self.proxy).status_code, 200)

    def test_public_demo_blocks_writes_even_when_write_flags_in_environment_are_enabled(self):
        self.assertEqual(self.client.get(reverse("catalog:index"), **self.proxy).status_code, 200)
        self.assertEqual(self.client.get(reverse("polls:detail", args=[self.round.pk]), **self.proxy).status_code, 200)
        self.assertEqual(self.client.post(reverse("accounts:register"), **self.proxy).status_code, 403)
        self.client.force_login(self.moderator)
        for name, args in (
            ("catalog:create", []), ("catalog:submit", [self.idea.pk]),
            ("catalog:moderate", [self.idea.pk]), ("catalog:suggestion", []),
            ("polls:vote", [self.round.pk]),
        ):
            with self.subTest(route=name):
                self.assertEqual(self.client.post(reverse(name, args=args), **self.proxy).status_code, 403)
        self.assertEqual(self.client.get(reverse("catalog:queue"), **self.proxy).status_code, 403)
        self.client.force_login(self.organizer)
        self.assertEqual(
            self.client.post(reverse("surveys:create", args=[self.idea.pk]), **self.proxy).status_code, 403,
        )

    @override_settings(
        PUBLIC_DEMO=False, CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True, TUNNEL_ACCESS_PASSWORD="test-access",
    )
    def test_writable_tunnel_requires_access_then_accepts_registration_and_initiative(self):
        browser = Client(enforce_csrf_checks=True)
        register = reverse("accounts:register")
        anonymous = browser.get(register, **self.proxy)
        self.assertEqual(anonymous.status_code, 401)
        self.assertTrue(anonymous["WWW-Authenticate"].startswith("Basic "))
        self.assertIn("no-store", anonymous["Cache-Control"])
        self.assertEqual(browser.get(register, HTTP_AUTHORIZATION="Basic invalid", **self.proxy).status_code, 401)
        self.assertEqual(browser.post(register, **self.proxy).status_code, 401)

        credentials = b64encode(b"demo:test-access").decode()
        authorized = self.proxy | {"HTTP_AUTHORIZATION": f"Basic {credentials}", "HTTP_ORIGIN": TUNNEL_ORIGIN}
        page = browser.get(register, **authorized)
        self.assertContains(page, "Используйте вымышленные данные")
        self.assertIn("no-store", page["Cache-Control"])
        account = {
            "phone": "+79140006803", "password1": self.password, "password2": self.password,
            "personal_data_consent": "on",
            "csrfmiddlewaretoken": str(page.context["csrf_token"]),
        }
        self.assertEqual(browser.post(register, account, **authorized).status_code, 302)

        create = reverse("catalog:create")
        form = browser.get(create, **authorized)
        idea = {
            "title": "Тестовое освещение", "description": "Установить фонари.",
            "kind": Initiative.Kind.CONTEST,
            "latitude": "62.028100", "longitude": "129.732500", "territory": "avtodorozhny",
            "csrfmiddlewaretoken": str(form.context["csrf_token"]),
        }
        self.assertEqual(browser.post(create, idea, **authorized).status_code, 302)
        self.assertTrue(Initiative.objects.filter(title=idea["title"], author__phone=account["phone"]).exists())
