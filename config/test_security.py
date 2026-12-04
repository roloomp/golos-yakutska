from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Permission
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User

PHONE = "+79140006001"
PASSWORD = "Wn3-test-account-78"


@override_settings(PUBLIC_DEMO=False, PASSWORD_RESET_ORIGIN="https://accounts.example.com", SECURE_SSL_REDIRECT=False)
class LoginProtectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(PHONE, PASSWORD)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        clock = patch("config.limits.time")
        clock.start().time.return_value = 120
        self.addCleanup(clock.stop)

    def test_account_login_limit_is_shared_by_site_and_admin(self):
        with patch.dict("config.limits.RULES", {"accounts:login": (10, 1), "admin:login": (10, 1)}):
            self.client.post(reverse("accounts:login"), {"username": PHONE, "password": "wrong"})
            blocked = self.client.post(
                reverse("admin:login"), {"username": "8 (914) 000-60-01", "password": PASSWORD},
                REMOTE_ADDR="192.0.2.1",
            )
        self.assertEqual(blocked.status_code, 429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_recovery_limits_follow_normalized_identifier_across_peers(self):
        cases = (
            ("accounts:password_reset", {"email": "resident@example.com"}, {"email": "RESIDENT@EXAMPLE.COM"}),
            ("accounts:password_recover", {"phone": PHONE}, {"phone": "8 (914) 000-60-01"}),
        )
        for route, first, second in cases:
            with self.subTest(route=route), patch.dict("config.limits.RULES", {route: (10, 1)}):
                url = reverse(route)
                self.assertNotEqual(self.client.post(url, first).status_code, 429)
                self.assertEqual(self.client.post(url, second, REMOTE_ADDR="192.0.2.2").status_code, 429)

    def test_login_rotates_session_and_get_does_not_redirect_signed_in_user(self):
        url = reverse("accounts:login")
        guest_page = self.client.get(url)
        session = self.client.session
        session["test"] = "value"
        session.save()
        old_key = session.session_key
        self.assertRedirects(
            self.client.post(url, {"username": PHONE, "password": PASSWORD}), reverse("accounts:profile"),
        )
        self.assertNotEqual(old_key, self.client.session.session_key)
        self.assertEqual(self.client.get(url).status_code, guest_page.status_code)
        active_key = self.client.session.session_key
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.client.post(reverse("accounts:logout"))
        replay = Client()
        replay.cookies[settings.SESSION_COOKIE_NAME] = active_key
        self.assertEqual(replay.get(reverse("accounts:profile")).status_code, 302)

    def test_vote_results_read_has_a_peer_limit(self):
        url = reverse("polls:results", args=[1])
        with patch.dict("config.limits.RULES", {"polls:results": (1, 0)}):
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.get(url, HTTP_X_FORWARDED_FOR="192.0.2.1").status_code, 429)

    def test_password_must_not_resemble_login_phone(self):
        with self.assertRaises(ValidationError) as error:
            validate_password(PHONE + "!", self.user)
        self.assertIn("password_too_similar", [item.code for item in error.exception.error_list])


class UserAdminProtectionTests(TestCase):
    def test_non_superuser_cannot_manage_user_accounts_even_with_model_permissions(self):
        staff = User.objects.create_user(PHONE, PASSWORD, is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(
            content_type__app_label="accounts", content_type__model="user",
        ))
        admin = User.objects.create_superuser("+79140006002", PASSWORD)
        self.client.force_login(staff)
        for route, args in (
            ("admin:accounts_user_changelist", []),
            ("admin:accounts_user_add", []),
            ("admin:accounts_user_change", [staff.pk]),
            ("admin:accounts_user_change", [admin.pk]),
            ("admin:accounts_user_delete", [admin.pk]),
            ("admin:auth_user_password_change", [admin.pk]),
        ):
            with self.subTest(route=route, args=args):
                self.assertEqual(self.client.get(reverse(route, args=args), secure=True).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("admin:accounts_user_change", args=[staff.pk]), secure=True).status_code, 403,
        )
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse("admin:accounts_user_changelist"), secure=True), PHONE)


@override_settings(
    SECURE_SSL_REDIRECT=True, SECURE_PROXY_SSL_HEADER=None, SECURE_HSTS_SECONDS=31536000,
    SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
)
class BrowserSecurityTests(TestCase):
    def test_https_is_required_and_headers_cover_normal_and_error_responses(self):
        url = reverse("accounts:login")
        insecure = self.client.get(url, HTTP_X_FORWARDED_PROTO="https")
        self.assertRedirects(insecure, "https://testserver" + url, status_code=301, fetch_redirect_response=False)
        self.assertNotIn("Strict-Transport-Security", insecure.headers)
        secure = self.client.get(url, secure=True)
        missing = self.client.get("/missing/", secure=True)
        for response, code in ((secure, 200), (missing, 404)):
            self.assertEqual(response.status_code, code)
            self.assertTrue(response.headers["Strict-Transport-Security"].startswith("max-age=31536000"))
            self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(response.headers["X-Frame-Options"], "DENY")
            policy = response.headers["Content-Security-Policy"]
            self.assertIn("script-src 'self'", policy)
            self.assertNotIn("'unsafe-inline'", next(rule for rule in policy.split(";") if "script-src" in rule))
            self.assertIn("frame-ancestors 'none'", policy)
            self.assertIn("geolocation=(self)", response.headers["Permissions-Policy"])
        self.assertNotContains(secure, "<script>")

    def test_session_and_csrf_cookies_are_protected_and_csrf_token_stays_usable(self):
        User.objects.create_user(PHONE, PASSWORD)
        browser = Client(enforce_csrf_checks=True)
        url = reverse("accounts:login")
        page = browser.get(url, secure=True)
        token = str(page.context["csrf_token"])
        self.assertEqual(browser.post(
            url, {"username": PHONE, "password": PASSWORD, "csrfmiddlewaretoken": token},
            secure=True, HTTP_ORIGIN="https://other.example",
        ).status_code, 403)
        response = browser.post(
            url, {"username": PHONE, "password": PASSWORD, "csrfmiddlewaretoken": token},
            secure=True, HTTP_ORIGIN="https://testserver",
        )
        self.assertEqual(response.status_code, 302)
        for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
            cookie = response.cookies[name]
            self.assertTrue(cookie["secure"])
            self.assertTrue(cookie["httponly"])
            self.assertEqual(cookie["samesite"], "Lax")
