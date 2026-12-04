from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .models import Role, User
from .phone import normalize_phone
from .services import is_eligible_to_vote, link_gosuslugi_stub

PHONE = "+79141110001"
PASSWORD = "Kx9-secure-pass-77"


class NormalizePhoneTests(SimpleTestCase):
    def test_accepted_formats_give_one_value(self):
        for raw in ["+7 914 111-00-01", "8 (914) 111-00-01", "89141110001", "79141110001", "9141110001"]:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone(raw), PHONE)

    def test_rejected_values(self):
        for raw in ["", "12345", "+1 202 555 0100", "+7 411 222-33-44", "abc", "+7914111000123"]:
            with self.subTest(raw=raw):
                with self.assertRaises(ValidationError):
                    normalize_phone(raw)


class UserModelTests(TestCase):
    def test_create_user_normalizes_and_hashes_password(self):
        user = User.objects.create_user("8 914 111-00-01", PASSWORD)
        self.assertEqual(user.phone, PHONE)
        self.assertNotEqual(user.password, PASSWORD)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertEqual(user.role, Role.RESIDENT)
        self.assertIsNone(user.gosuslugi_linked_at)

    def test_same_phone_in_other_format_is_rejected_by_database(self):
        User.objects.create_user("89141110001", PASSWORD)
        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user("+7 914 111-00-01", PASSWORD)

    def test_public_name_never_contains_phone(self):
        anonymous = User.objects.create_user(PHONE, PASSWORD)
        named = User.objects.create_user("+79141110002", PASSWORD, display_name="Айсен")
        self.assertEqual(named.public_name, "Айсен")
        self.assertEqual(anonymous.public_name, f"Житель №{anonymous.pk}")
        self.assertNotIn("914", anonymous.public_name)

    def test_create_superuser(self):
        admin = User.objects.create_superuser("+79141110009", PASSWORD)
        self.assertTrue(admin.is_staff and admin.is_superuser)


@override_settings(PUBLIC_DEMO=False)
class RegistrationTests(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)

    url = reverse("accounts:register")

    def test_registration_explains_data_use_and_links_to_about(self):
        response = self.client.get(self.url)
        about = reverse("about")
        self.assertContains(response, "Номер телефона и пароль нужны для входа.")
        self.assertContains(response, "Номер скрыт от других жителей.")
        self.assertContains(response, f'href="{about}#personal-data"')
        self.assertContains(self.client.get(about), '<h2 id="personal-data">Как используются данные</h2>', html=True)

    def data(self, **overrides):
        data = {
            "phone": "+7 914 111-00-01",
            "display_name": "",
            "password1": PASSWORD,
            "password2": PASSWORD,
            "personal_data_consent": "on",
        }
        data.update(overrides)
        return data

    @override_settings(PUBLIC_DEMO=True)
    def test_public_demo_has_closed_registration(self):
        self.assertNotContains(self.client.get(reverse("accounts:login")), self.url)
        self.assertEqual(self.client.post(self.url, self.data()).status_code, 403)
        self.assertFalse(User.objects.exists())

    def test_registration_creates_user_and_logs_in(self):
        response = self.client.post(self.url, self.data())
        self.assertRedirects(response, reverse("accounts:profile"))
        user = User.objects.get(phone=PHONE)
        self.assertEqual(self.client.session["_auth_user_id"], str(user.pk))
        self.assertIsNone(user.gosuslugi_linked_at)

    def test_registration_returns_to_next(self):
        response = self.client.post(self.url, self.data(next="/admin/"))
        self.assertRedirects(response, "/admin/", fetch_redirect_response=False)

    def test_foreign_next_is_ignored(self):
        response = self.client.post(self.url, self.data(next="https://evil.example/"))
        self.assertRedirects(response, reverse("accounts:profile"))

    def test_duplicate_phone_in_other_format(self):
        User.objects.create_user(PHONE, PASSWORD)
        response = self.client.post(self.url, self.data(phone="89141110001"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Этот номер уже зарегистрирован.")
        self.assertEqual(User.objects.count(), 1)

    def test_invalid_phone_keeps_input(self):
        response = self.client.post(self.url, self.data(phone="12345"))
        self.assertContains(response, "Введите российский мобильный номер")
        self.assertContains(response, 'value="12345"')
        self.assertEqual(User.objects.count(), 0)

    def test_password_mismatch(self):
        response = self.client.post(self.url, self.data(password2="другой-пароль-123"))
        self.assertContains(response, "Пароли не совпадают.")
        self.assertEqual(User.objects.count(), 0)

    def test_registration_requires_personal_data_consent(self):
        data = self.data()
        del data["personal_data_consent"]
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Для регистрации необходимо согласие на обработку персональных данных.")
        self.assertFalse(User.objects.exists())

    def test_registration_page_has_consent_dialog(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'id="consent-dialog"')
        self.assertContains(response, "152-ФЗ")
        self.assertContains(response, "consent-dialog.js")
        self.assertContains(response, 'name="personal_data_consent"')

    def test_weak_password_is_rejected(self):
        response = self.client.post(self.url, self.data(password1="12345678", password2="12345678"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.count(), 0)


class LoginTests(TestCase):
    url = reverse("accounts:login")

    def setUp(self):
        self.user = User.objects.create_user(PHONE, PASSWORD)

    def test_login_with_any_phone_format(self):
        for raw in ["+79141110001", "8 914 111-00-01", "(914) 111-00-01"]:
            with self.subTest(raw=raw):
                self.client.logout()
                response = self.client.post(self.url, {"username": raw, "password": PASSWORD})
                self.assertRedirects(response, reverse("accounts:profile"))

    def test_wrong_password_gives_generic_error(self):
        response = self.client.post(self.url, {"username": PHONE, "password": "неверный"})
        self.assertContains(response, "Неверный номер телефона или пароль.")

    def test_unknown_phone_gives_same_error(self):
        response = self.client.post(self.url, {"username": "+79140000000", "password": PASSWORD})
        self.assertContains(response, "Неверный номер телефона или пароль.")

    def test_login_returns_to_next(self):
        response = self.client.post(self.url, {"username": PHONE, "password": PASSWORD, "next": "/admin/"})
        self.assertRedirects(response, "/admin/", fetch_redirect_response=False)

    def test_logout_requires_post(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        response = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(response, self.url)


class ProfileAndGosuslugiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(PHONE, PASSWORD)

    def test_profile_requires_login(self):
        url = reverse("accounts:profile")
        response = self.client.get(url)
        self.assertRedirects(response, f"{reverse('accounts:login')}?next={url}")

    def test_profile_shows_connect_button_until_linked(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("accounts:profile"))
        self.assertContains(response, "Подключить Госуслуги (демо)")
        link_gosuslugi_stub(self.user)
        response = self.client.get(reverse("accounts:profile"))
        self.assertNotContains(response, "Подключить Госуслуги (демо)")

    def test_link_requires_post_and_login(self):
        url = reverse("accounts:gosuslugi")
        self.assertEqual(self.client.post(url).status_code, 302)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.gosuslugi_linked_at)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_link_sets_mark_and_returns_to_next(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("accounts:gosuslugi"), {"next": "/admin/"})
        self.assertRedirects(response, "/admin/", fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.gosuslugi_linked_at)

    def test_second_link_keeps_first_timestamp(self):
        link_gosuslugi_stub(self.user)
        first = self.user.gosuslugi_linked_at
        link_gosuslugi_stub(self.user)
        self.user.refresh_from_db()
        self.assertEqual(self.user.gosuslugi_linked_at, first)


class EligibilityTests(TestCase):
    def test_voting_requires_linked_gosuslugi(self):
        from django.contrib.auth.models import AnonymousUser

        user = User.objects.create_user(PHONE, PASSWORD)
        self.assertFalse(is_eligible_to_vote(AnonymousUser()))
        self.assertFalse(is_eligible_to_vote(user))
        link_gosuslugi_stub(user)
        self.assertTrue(is_eligible_to_vote(user))

    def test_inactive_user_is_not_eligible(self):
        user = User.objects.create_user(PHONE, PASSWORD, is_active=False)
        link_gosuslugi_stub(user)
        self.assertFalse(is_eligible_to_vote(user))
