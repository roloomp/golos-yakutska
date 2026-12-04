from django.test import SimpleTestCase, TestCase
from django.urls import reverse


class HeaderTests(SimpleTestCase):
    def test_keyboard_order_follows_header_rows(self):
        response = self.client.get(reverse("guide"))
        self.assertEqual(response.status_code, 200)
        header = response.content.decode().split('<header class="masthead">', 1)[1].split("</header>", 1)[0]
        controls = ("wordmark", "account-link", "menu-toggle", "language-switcher", "display-size")
        positions = [header.index(f'class="{control}"') for control in controls]
        self.assertEqual(positions, sorted(positions))

    def test_header_has_no_search(self):
        response = self.client.get(reverse("guide"))
        header = response.content.decode().split('<header class="masthead">', 1)[1].split("</header>", 1)[0]
        self.assertNotIn('role="search"', header)

    def test_low_vision_button_is_off_by_default_and_mode_script_loads_before_body(self):
        html = self.client.get(reverse("guide")).content.decode()
        head, body = html.split("</head>", 1)
        self.assertIn("display-mode.js", head)
        self.assertIn(
            'class="display-size" type="button" aria-label="версия для слабовидящих" aria-pressed="false" hidden',
            body,
        )

    def test_low_vision_button_is_translated(self):
        response = self.client.get("/sah/guide/")
        self.assertContains(response, 'aria-label="Хараҕа мөлтөхтөргө"')

    def test_language_switch_on_login_keeps_url_and_uses_current_tab(self):
        query = "?next=/initiatives/"
        for selected, other in (("ru", "sah"), ("sah", "ru")):
            with self.subTest(selected=selected):
                response = self.client.get(f"/{selected}/accounts/login/{query}")
                self.assertContains(response, f'<span aria-current="true" lang="{selected}">')
                self.assertContains(response, f'href="/{other}/accounts/login/{query}" lang="{other}" rel="noopener">')

    def test_language_switch_after_form_error_preserves_original_tab(self):
        response = self.client.post("/ru/accounts/login/", {})
        self.assertContains(response, 'target="_blank" aria-describedby="language-form-note"')
        self.assertContains(response, 'id="language-form-note">')


class MascotTipTests(TestCase):
    def test_home_has_mascot_tip_with_link_to_guide(self):
        response = self.client.get(reverse("catalog:index"))
        self.assertContains(response, 'id="mascot-tip"')
        self.assertContains(response, 'id="mascot-tip-close"')
        self.assertContains(response, 'id="mascot-tip-reopen"')
        self.assertContains(response, 'data-start-expanded="false"')
        self.assertContains(response, f'<a href="{reverse("guide")}">')
