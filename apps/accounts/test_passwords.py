from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import Role, User

PHONE = "+79141110001"
PASSWORD = "Kx9-profile-pass-77"
NEW_PASSWORD = "V2-custom-pass-38"


@override_settings(PUBLIC_DEMO=False)
class ProfileEditingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(PHONE, PASSWORD, display_name="Участник")
        cls.other = User.objects.create_user("+79141110002", PASSWORD)

    def test_profile_explains_public_name_and_saved_territory(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("accounts:profile"))
        self.assertContains(response, "Имя видно рядом с вашими опубликованными инициативами и комментариями.")
        self.assertContains(response, "Выбранный округ сохраняется, чтобы сразу открывать каталог и голосования")
        self.assertContains(response, f'href="{reverse("about")}#personal-data"')

    def test_edit_only_own_allowed_fields(self):
        url = reverse("accounts:profile")
        self.assertRedirects(self.client.post(url, {"display_name": "Гость"}), f"/accounts/login/?next={url}")
        self.client.force_login(self.user)
        response = self.client.post(url, {
            "display_name": "  Автор инициативы  ", "territory": "gagarinsky",
            "id": self.other.pk, "phone": self.other.phone, "role": Role.MODERATOR,
            "password": NEW_PASSWORD, "is_staff": "on",
        })
        self.assertRedirects(response, url)
        self.user.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.user.display_name, "Автор инициативы")
        self.assertEqual(self.user.territory_id, "gagarinsky")
        self.assertEqual((self.user.role, self.user.phone), (Role.RESIDENT, PHONE))
        self.assertFalse(self.user.is_staff)
        self.assertTrue(self.user.check_password(PASSWORD))
        self.assertEqual(self.other.display_name, "")

    def test_invalid_profile_is_not_saved_and_territory_only_post_keeps_name(self):
        self.client.force_login(self.user)
        url = reverse("accounts:profile")
        invalid = self.client.post(url, {"display_name": "я" * 61, "territory": "missing"})
        self.assertEqual(set(invalid.context["form"].errors), {"display_name", "territory"})
        self.user.refresh_from_db()
        self.assertIsNone(self.user.territory_id)
        self.assertEqual(self.user.display_name, "Участник")
        self.assertRedirects(self.client.post(url, {"territory": "gagarinsky"}), url)
        self.user.refresh_from_db()
        self.assertEqual(self.user.territory_id, "gagarinsky")
        self.assertEqual(self.user.display_name, "Участник")


@override_settings(PUBLIC_DEMO=False)
class PasswordManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(PHONE, PASSWORD)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.profile = reverse("accounts:profile")
        self.login = reverse("accounts:login")
        self.change = reverse("accounts:password_change")
        self.issue = reverse("accounts:recovery_code")
        self.recover = reverse("accounts:password_recover")

    def passwords(self, **overrides):
        return {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD, **overrides}

    def issue_code(self):
        response = self.client.post(self.issue, {"password": PASSWORD})
        code = response.context["issued_code"]
        self.assertContains(response, code)
        self.assertIn("no-store", response.headers["Cache-Control"])
        return code

    def test_password_change_validates_passwords_and_keeps_current_session(self):
        self.client.force_login(self.user)
        second_session = Client()
        second_session.force_login(self.user)
        code = self.issue_code()
        invalid = self.client.post(self.change, self.passwords(old_password="неверный"))
        self.assertEqual(invalid.context["form"].errors.as_data()["old_password"][0].code, "password_incorrect")
        mismatch = self.client.post(self.change, self.passwords(old_password=PASSWORD, new_password2="другой"))
        self.assertEqual(mismatch.context["form"].errors.as_data()["new_password2"][0].code, "password_mismatch")
        weak = self.client.post(self.change, self.passwords(
            old_password=PASSWORD, new_password1="12345678", new_password2="12345678",
        ))
        self.assertIn("new_password2", weak.context["form"].errors)
        self.assertNotContains(weak, PASSWORD)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
        self.assertTrue(self.user.recovery_code_hash)

        self.assertRedirects(self.client.post(self.change, self.passwords(old_password=PASSWORD)), self.profile)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertNotEqual(self.user.password, NEW_PASSWORD)
        self.assertFalse(self.user.recovery_code_hash)
        self.assertEqual(second_session.get(self.profile).status_code, 302)
        reset = Client().post(self.recover, self.passwords(phone=PHONE, recovery_code=code))
        self.assertContains(reset, "Номер телефона или резервный код неверен.")

    def test_recovery_code_is_shown_once_and_reset_validates_and_consumes_it(self):
        self.client.force_login(self.user)
        code = self.issue_code()
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.recovery_code_hash, code)
        self.assertNotContains(self.client.get(self.issue), code)
        self.assertNotContains(self.client.get(self.profile), code)
        guest = Client()
        data = self.passwords(phone="8 (914) 111-00-01", recovery_code=code)
        weak = guest.post(self.recover, {**data, "new_password1": "12345678", "new_password2": "12345678"})
        self.assertIn("new_password2", weak.context["password_form"].errors)
        mismatch = guest.post(self.recover, {**data, "new_password2": "другой"})
        self.assertEqual(
            mismatch.context["password_form"].errors.as_data()["new_password2"][0].code, "password_mismatch",
        )
        self.assertNotContains(mismatch, code)
        self.assertNotContains(mismatch, NEW_PASSWORD)
        self.assertRedirects(guest.post(self.recover, data), self.login)
        self.assertNotIn("_auth_user_id", guest.session)
        self.assertEqual(self.client.get(self.profile).status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertFalse(self.user.recovery_code_hash)
        self.assertContains(guest.post(self.recover, data), "Номер телефона или резервный код неверен.")
        self.assertContains(guest.post(self.login, {"username": PHONE, "password": PASSWORD}),
                            "Неверный номер телефона или пароль.")
        self.assertRedirects(guest.post(self.login, {"username": PHONE, "password": NEW_PASSWORD}), self.profile)

    def test_wrong_unknown_inactive_and_replaced_codes_give_same_error(self):
        self.client.force_login(self.user)
        invalid = self.client.post(self.issue, {"password": "неверный"})
        self.assertIn("password", invalid.context["form"].errors)
        self.assertIsNone(invalid.context["issued_code"])
        old_code = self.issue_code()
        current_code = self.issue_code()
        self.assertNotEqual(old_code, current_code)
        guest = Client()
        bad_code = "A" * 43
        failures = ((PHONE, bad_code), ("+79141110009", current_code), (PHONE, old_code))
        for phone, code in failures:
            response = guest.post(self.recover, self.passwords(phone=phone, recovery_code=code))
            self.assertContains(response, "Номер телефона или резервный код неверен.")
            self.assertNotContains(response, code)
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        response = guest.post(self.recover, self.passwords(phone=PHONE, recovery_code=current_code))
        self.assertContains(response, "Номер телефона или резервный код неверен.")

    def test_password_changed_outside_profile_invalidates_recovery_code(self):
        self.client.force_login(self.user)
        code = self.issue_code()
        self.user.set_password(NEW_PASSWORD)
        self.user.save(update_fields=["password"])
        response = Client().post(self.recover, self.passwords(phone=PHONE, recovery_code=code))
        self.assertContains(response, "Номер телефона или резервный код неверен.")

    def test_access_csrf_and_demo_restrictions(self):
        for url in (self.change, self.issue):
            self.assertRedirects(self.client.get(url), f"{self.login}?next={url}")
            self.assertEqual(self.client.post(url).status_code, 302)
        self.assertContains(self.client.get(self.login), self.recover)
        csrf = Client(enforce_csrf_checks=True)
        self.assertEqual(csrf.post(self.recover).status_code, 403)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(self.change).status_code, 403)
        self.assertEqual(csrf.post(self.issue).status_code, 403)
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(self.recover), self.profile)
        with override_settings(PUBLIC_DEMO=True):
            self.assertNotContains(self.client.get(self.profile), self.issue)
            self.assertEqual(self.client.post(self.issue, {"password": PASSWORD}).status_code, 403)
            self.assertEqual(self.client.post(self.change, self.passwords(old_password=PASSWORD)).status_code, 403)
            self.assertEqual(Client().post(self.recover).status_code, 403)
            self.assertNotContains(Client().get(self.login), self.recover)
            self.assertRedirects(self.client.post(self.profile, {"display_name": "Чужое имя"}), self.profile)
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_name, "")
