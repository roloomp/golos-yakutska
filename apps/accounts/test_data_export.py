from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from .models import User


class ProfileDataExportTests(TestCase):
    def test_export_is_private_requires_current_password_and_contains_only_profile_fields(self):
        cache.clear()
        self.addCleanup(cache.clear)
        password = "Wn4-test-account-83"
        user = User.objects.create_user(
            "+79140006101", password, email="resident@example.com", display_name="Тестовый житель",
            recovery_code_hash="internal-digest",
        )
        other = User.objects.create_user("+79140006102", password, email="other@example.com")
        url = reverse("accounts:data_export")
        self.assertEqual(self.client.get(url, secure=True).status_code, 302)
        self.client.force_login(user)
        self.assertNotContains(self.client.get(url, secure=True), user.email)
        wrong = self.client.post(url, {"password": "wrong"}, secure=True)
        self.assertContains(wrong, "Неверный текущий пароль.")
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(user)
        self.assertEqual(csrf.post(url, {"password": password}, secure=True).status_code, 403)
        response = self.client.post(url, {"password": password, "user": other.pk}, secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Disposition"], 'attachment; filename="profile.json"')
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(set(response.json()), {
            "phone", "recovery_email", "display_name", "territory", "date_joined", "demo_verification_at",
        })
        self.assertEqual(response.json()["phone"], user.phone)
        self.assertEqual(response.json()["recovery_email"], user.email)
        self.assertNotIn("internal-digest", response.content.decode())
