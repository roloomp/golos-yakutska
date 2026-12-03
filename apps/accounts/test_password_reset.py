from datetime import datetime, timedelta
from smtplib import SMTPRecipientsRefused
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import PasswordResetRequest, User

EMAIL = "resident@example.com"
PHONE = "+79141110001"
PASSWORD = "Kx9-profile-pass-77"
NEW_PASSWORD = "V2-custom-pass-38"


@override_settings(PUBLIC_DEMO=False, PASSWORD_RESET_ORIGIN="https://accounts.example.com")
class PasswordResetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(PHONE, PASSWORD, email=EMAIL)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.reset = reverse("accounts:password_reset")
        self.done = reverse("accounts:password_reset_done")
        self.complete = reverse("accounts:password_reset_complete")
        self.passwords = {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}

    def request_link(self):
        self.assertRedirects(self.client.post(self.reset, {"email": EMAIL}), self.done)
        call_command("send_password_reset_emails")
        self.assertEqual(len(mail.outbox), 1)
        link = next(line for line in mail.outbox[0].body.splitlines() if line.startswith("https://"))
        parsed = urlsplit(link)
        self.assertEqual(parsed.netloc, "accounts.example.com")
        return parsed.path

    def test_request_has_same_response_and_defers_lookup_for_every_valid_address(self):
        User.objects.create_user("+79141110002", PASSWORD, email="inactive@example.com", is_active=False)
        User.objects.create_user("+79141110003", email="unusable@example.com")
        User.objects.create_user("+79141110004", PASSWORD)
        User.objects.create_user("+79141110005", PASSWORD)
        addresses = [EMAIL.upper(), "unknown@example.com", "inactive@example.com", "unusable@example.com"]
        with patch.object(PasswordResetForm, "get_users", side_effect=AssertionError):
            for address in addresses:
                self.assertRedirects(self.client.post(self.reset, {"email": address}), self.done)
        self.assertEqual(list(PasswordResetRequest.objects.order_by("pk").values_list("email", flat=True)), addresses)
        self.assertEqual(mail.outbox, [])
        self.assertContains(self.client.get(self.done), "Если для этого адреса доступно восстановление")

        with self.assertLogs("golos.audit") as events, self.captureOnCommitCallbacks(execute=True):
            call_command("send_password_reset_emails")
        self.assertEqual([message.to for message in mail.outbox], [[EMAIL]])
        self.assertFalse(PasswordResetRequest.objects.exists())
        statuses = [event.event_fields["status"] for event in events.records]
        self.assertEqual(statuses, ["accepted_by_mail_backend"] + ["no_eligible_account"] * 3)

    def test_smtp_rejection_is_logged_without_the_address(self):
        PasswordResetRequest.objects.create(email=EMAIL)
        error = SMTPRecipientsRefused({EMAIL: (550, f"Rejected recipient {EMAIL}".encode())})
        with (
            patch("apps.accounts.management.commands.send_password_reset_emails.send_mail", side_effect=error),
            self.assertLogs("golos.security", "WARNING") as events,
            self.captureOnCommitCallbacks(execute=True),
        ):
            call_command("send_password_reset_emails")

        event, = events.records
        self.assertEqual(event.event_fields["status"], "send_failed")
        self.assertEqual(event.event_fields["status_code"], 550)
        self.assertIsNone(event.exc_info)
        self.assertNotIn(EMAIL, str(event.event_fields))
        self.assertFalse(PasswordResetRequest.objects.exists())

    def test_success_invalidates_link_and_other_sessions_and_clears_recovery_code(self):
        signed_in = Client()
        signed_in.force_login(self.user)
        recovery = signed_in.post(reverse("accounts:recovery_code"), {"password": PASSWORD})
        code = recovery.context["issued_code"]
        link = self.request_link()
        opened = self.client.get(link)
        self.assertEqual(opened.headers["Referrer-Policy"], "no-referrer")
        self.assertIn("no-store", opened.headers["Cache-Control"])
        confirm = opened.url
        self.assertTrue(confirm.endswith("/set-password/"))
        self.assertFalse(Client().get(confirm).context["validlink"])
        second = Client()
        self.assertRedirects(second.get(link), confirm, fetch_redirect_response=False)

        weak = dict.fromkeys(self.passwords, "12345678")
        self.assertIn("new_password2", self.client.post(confirm, weak).context["form"].errors)
        self.assertRedirects(self.client.post(confirm, self.passwords), self.complete)
        self.assertFalse(self.client.get(link).context["validlink"])
        self.assertFalse(second.post(confirm, self.passwords).context["validlink"])
        self.assertFalse(self.client.session.get("_auth_user_id"))
        self.assertEqual(signed_in.get(reverse("accounts:profile")).status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertEqual(self.user.recovery_code_hash, "")

        recover = self.client.post(
            reverse("accounts:password_recover"), {**self.passwords, "phone": PHONE, "recovery_code": code},
        )
        self.assertContains(recover, "Номер телефона или резервный код неверен.")
        self.assertRedirects(
            self.client.post(reverse("accounts:login"), {"username": PHONE, "password": NEW_PASSWORD}),
            reverse("accounts:profile"),
        )

    @override_settings(PASSWORD_RESET_TIMEOUT=60)
    def test_expired_link_fails_even_after_opening_form(self):
        now = datetime(2026, 1, 1, 12)
        with patch.object(default_token_generator, "_now", return_value=now):
            link = self.request_link()
            confirm = self.client.get(link).url
            self.assertTrue(self.client.get(confirm).context["validlink"])
        with patch.object(default_token_generator, "_now", return_value=now + timedelta(seconds=61)):
            self.assertFalse(self.client.get(link).context["validlink"])
            self.assertFalse(self.client.post(confirm, self.passwords).context["validlink"])
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_malformed_link_and_deactivated_account_cannot_reset_password(self):
        invalid = reverse("accounts:password_reset_confirm", args=["invalid", "invalid"])
        self.assertFalse(self.client.get(invalid).context["validlink"])
        link = self.request_link()
        confirm = self.client.get(link).url
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertFalse(self.client.post(confirm, self.passwords).context["validlink"])

    def test_invalid_email_csrf_and_demo_restrictions(self):
        login = reverse("accounts:login")
        self.assertContains(self.client.get(login), self.reset)
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.reset, {"email": EMAIL}).status_code, 403)
        self.assertIn("email", self.client.post(self.reset, {"email": "invalid"}).context["form"].errors)
        self.assertFalse(PasswordResetRequest.objects.exists())
        link = self.request_link()
        csrf = Client(enforce_csrf_checks=True)
        self.assertEqual(csrf.post(csrf.get(link).url, self.passwords).status_code, 403)
        with override_settings(PUBLIC_DEMO=True):
            self.assertNotContains(self.client.get(login), self.reset)
            for url in (self.reset, self.done, link, self.complete):
                self.assertEqual(self.client.get(url).status_code, 403)

    @override_settings(PASSWORD_RESET_TIMEOUT=60)
    def test_delivery_discards_stale_request(self):
        request = PasswordResetRequest.objects.create(email=EMAIL)
        PasswordResetRequest.objects.filter(pk=request.pk).update(created_at=timezone.now() - timedelta(seconds=61))
        call_command("send_password_reset_emails")
        self.assertEqual(mail.outbox, [])
        self.assertFalse(PasswordResetRequest.objects.exists())
