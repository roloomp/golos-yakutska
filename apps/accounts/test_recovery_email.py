from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import PasswordResetRequest, User

PHONE = "+79141110001"
OTHER_PHONE = "+79141110002"
PASSWORD = "Kx9-profile-pass-77"
NEW_PASSWORD = "V2-custom-pass-38"
EMAIL = "resident@example.com"


@override_settings(PUBLIC_DEMO=False, PASSWORD_RESET_ORIGIN="https://accounts.example.com")
class RegistrationEmailTests(TestCase):
    def data(self, **overrides):
        data = {
            "phone": PHONE, "display_name": "", "email": "", "password1": PASSWORD, "password2": PASSWORD,
            "personal_data_consent": "on",
        }
        data.update(overrides)
        return data

    def test_email_is_optional(self):
        self.client.post(reverse("accounts:register"), self.data())
        self.assertEqual(User.objects.get(phone=PHONE).email, "")

    def test_registration_saves_email(self):
        response = self.client.post(reverse("accounts:register"), self.data(email=f" {EMAIL} "))
        self.assertRedirects(response, reverse("accounts:profile"))
        self.assertEqual(User.objects.get(phone=PHONE).email, EMAIL)

    def test_invalid_and_taken_email_are_rejected(self):
        User.objects.create_user(OTHER_PHONE, PASSWORD, email=EMAIL)
        url = reverse("accounts:register")
        self.assertIn("email", self.client.post(url, self.data(email="not-an-email")).context["form"].errors)
        taken = self.client.post(url, self.data(email=EMAIL.upper()))
        self.assertContains(taken, "Эта почта уже привязана к другому аккаунту.")
        self.assertFalse(User.objects.filter(phone=PHONE).exists())

    def test_registration_page_shows_email_field(self):
        self.assertContains(self.client.get(reverse("accounts:register")), 'name="email"')

    def test_registered_email_can_reset_password_by_link(self):
        self.client.post(reverse("accounts:register"), self.data(email=EMAIL))
        self.client.post(reverse("accounts:logout"))
        self.client.post(reverse("accounts:password_reset"), {"email": EMAIL})
        call_command("send_password_reset_emails")
        self.assertEqual([message.to for message in mail.outbox], [[EMAIL]])
        self.assertIn("«Голосе Якутии»", mail.outbox[0].body)
        link = next(line for line in mail.outbox[0].body.splitlines() if line.startswith("https://"))
        confirm = self.client.get(link.removeprefix("https://accounts.example.com")).url
        passwords = {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}
        self.assertRedirects(self.client.post(confirm, passwords), reverse("accounts:password_reset_complete"))
        self.assertTrue(User.objects.get(phone=PHONE).check_password(NEW_PASSWORD))


@override_settings(PUBLIC_DEMO=False)
class RecoveryEmailViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(PHONE, PASSWORD)
        cls.url = reverse("accounts:recovery_email")

    def setUp(self):
        self.client.force_login(self.user)

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response.url)

    def test_profile_links_to_email_page(self):
        response = self.client.get(reverse("accounts:profile"))
        self.assertContains(response, self.url)
        self.assertContains(response, "не указана")

    def test_saves_email_after_password_check(self):
        response = self.client.post(self.url, {"email": EMAIL, "password": PASSWORD})
        self.assertRedirects(response, reverse("accounts:profile"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, EMAIL)
        self.assertContains(self.client.get(reverse("accounts:profile")), EMAIL)

    def test_wrong_password_does_not_change_email(self):
        response = self.client.post(self.url, {"email": EMAIL, "password": "wrong"})
        self.assertContains(response, "Неверный текущий пароль.")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "")

    def test_empty_email_removes_it(self):
        User.objects.filter(pk=self.user.pk).update(email=EMAIL)
        self.assertRedirects(
            self.client.post(self.url, {"email": "", "password": PASSWORD}), reverse("accounts:profile"),
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "")

    def test_email_of_other_account_is_rejected_but_own_can_be_resaved(self):
        User.objects.create_user(OTHER_PHONE, PASSWORD, email=EMAIL)
        response = self.client.post(self.url, {"email": EMAIL.upper(), "password": PASSWORD})
        self.assertContains(response, "Эта почта уже привязана к другому аккаунту.")
        User.objects.filter(pk=self.user.pk).update(email="mine@example.com")
        self.assertRedirects(
            self.client.post(self.url, {"email": "MINE@example.com", "password": PASSWORD}),
            reverse("accounts:profile"),
        )

    def test_closed_in_public_demo(self):
        with override_settings(PUBLIC_DEMO=True):
            self.assertEqual(self.client.get(self.url).status_code, 403)


@override_settings(PUBLIC_DEMO=False, PASSWORD_RESET_ORIGIN="https://accounts.example.com")
class SendEmailsLoopTests(TestCase):
    def test_loop_sends_queued_mail_and_stops_on_interrupt(self):
        User.objects.create_user(PHONE, PASSWORD, email=EMAIL)
        PasswordResetRequest.objects.create(email=EMAIL)
        command = "apps.accounts.management.commands.send_password_reset_emails"
        with patch(f"{command}.time.sleep", side_effect=KeyboardInterrupt):
            call_command("send_password_reset_emails", "--loop", "--interval", "1")
        self.assertEqual([message.to for message in mail.outbox], [[EMAIL]])
        self.assertFalse(PasswordResetRequest.objects.exists())

    def test_loop_survives_delivery_failure(self):
        PasswordResetRequest.objects.create(email=EMAIL)
        command = "apps.accounts.management.commands.send_password_reset_emails"
        with (
            patch(f"{command}.Command.process", side_effect=OSError("smtp down")),
            patch(f"{command}.time.sleep", side_effect=KeyboardInterrupt),
        ):
            call_command("send_password_reset_emails", "--loop")


class RecoverPageMethodsTests(TestCase):
    @override_settings(PUBLIC_DEMO=False, PASSWORD_RESET_ORIGIN="https://accounts.example.com")
    def test_code_page_only_offers_code_form_even_when_email_reset_is_open(self):
        response = self.client.get(reverse("accounts:password_recover"))
        self.assertContains(response, 'name="recovery_code"')
        self.assertNotContains(response, 'name="email"')
        self.assertNotContains(response, reverse("accounts:password_reset"))
