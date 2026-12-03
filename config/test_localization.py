from django.test import Client, TestCase, override_settings

from apps.testing import CatalogCase


class InterfaceLocaleTests(TestCase):
    def test_ru_alias_and_legacy_path_show_russian(self):
        for path in ("/guide/", "/ru/guide/"):
            with self.subTest(path=path):
                response = self.client.get(path, HTTP_ACCEPT_LANGUAGE="sah")
                self.assertContains(response, '<html lang="ru">')
                self.assertContains(response, 'href="/sah/guide/"')
                self.assertEqual(response.headers["Content-Language"], "ru")

    def test_switch_preserves_filters_and_requires_no_post(self):
        query = "topic=yards&territory=&q=%D0%A1%D0%B2%D0%B5%D1%82"
        for path, other in (("/ru", "/sah"), ("/sah", "/ru")):
            with self.subTest(path=path):
                response = self.client.get(f"{path}/initiatives/?{query}")
                self.assertContains(response, f'href="{other}/initiatives/?{query.replace("&", "&amp;")}"')

    @override_settings(PUBLIC_DEMO=True)
    def test_public_demo_still_blocks_localized_registration(self):
        self.assertEqual(self.client.post("/sah/accounts/register/").status_code, 403)
        self.assertEqual(self.client.post("/ru/accounts/register/").status_code, 403)


class LocalizedInitiativeTests(CatalogCase):
    def test_card_switch_keeps_resource_and_localized_forms_keep_permissions(self):
        initiative = self.initiative()
        path = f"/initiatives/{initiative.pk}/"
        anonymous = Client()
        self.assertEqual(anonymous.get(f"/sah{path}").status_code, 404)
        self.client.force_login(self.author)
        response = self.client.get(f"/sah{path}?topic=yards")
        self.assertContains(response, f'href="/ru{path}?topic=yards"')
        self.assertContains(response, f'action="/sah{path}submit/"')
        self.assertContains(response, initiative.title)

    def test_existing_write_route_accepts_both_explicit_language_paths(self):
        self.client.force_login(self.author)
        for prefix, redirect_prefix in (("/ru", ""), ("/sah", "/sah")):
            with self.subTest(prefix=prefix):
                response = self.client.post(f"{prefix}/initiatives/new/", self.data())
                initiative = self.author.initiative_set.latest("pk")
                self.assertRedirects(response, f"{redirect_prefix}/initiatives/{initiative.pk}/")
