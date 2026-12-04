import json
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.urls import reverse

from apps.testing import CatalogCase, CheckpointCase

from .models import Category, Initiative

Status = Initiative.Status


class CatalogAuthoringTests(CatalogCase):
    def test_proposal_type_is_preselected_but_post_uses_the_radio_choice(self):
        self.client.force_login(self.author)
        create = self.url("create")
        for kind in Initiative.Kind.values:
            with self.subTest(kind=kind):
                response = self.client.get(create, {"kind": kind})
                self.assertEqual(response.context["form"]["kind"].value(), kind)
                self.assertContains(response, "Масштабная инициатива (конкурсная)")
        self.assertIsNone(self.client.get(create, {"kind": "other"}).context["form"]["kind"].value())
        response = self.client.post(f"{create}?kind=contest", self.data(kind=Initiative.Kind.LOCAL))
        idea = Initiative.objects.get()
        self.assertRedirects(response, self.url("detail", idea.pk))
        self.assertEqual(idea.kind, Initiative.Kind.LOCAL)

    @override_settings(YANDEX_TILES_API_KEY="browser-test-key", YANDEX_GEOCODER_API_KEY="server-test-key")
    def test_address_search_keeps_key_on_server_and_uses_only_exact_results(self):
        self.client.force_login(self.author)
        response = self.client.get(self.url("create"))
        self.assertContains(response, "Найти адрес на карте")
        self.assertNotContains(response, "server-test-key")
        search = self.url("geocode")
        self.assertEqual(self.client.get(search).status_code, 405)
        self.assertEqual(self.client.post(search, {"address": " "}).status_code, 400)

        metadata = {"precision": "exact", "text": "Якутск, ул. Примерная, 42"}
        result = {
            "response": {"GeoObjectCollection": {"featureMember": [{"GeoObject": {
                "metaDataProperty": {"GeocoderMetaData": metadata},
                "Point": {"pos": "129.7325 62.0281"},
            }}]}},
        }
        with patch("apps.catalog.geocoding.urlopen") as request:
            request.return_value = BytesIO(json.dumps(result).encode())
            response = self.client.post(search, {"address": " Якутск, ул. Примерная, 42 "})
            self.assertEqual(response.json(), {
                "latitude": 62.0281, "longitude": 129.7325, "address": metadata["text"],
            })
            upstream_url = urlsplit(request.call_args.args[0])
            self.assertEqual(upstream_url.netloc, "geocode-maps.yandex.ru")
            self.assertIn(("geocode", metadata["text"]), parse_qsl(upstream_url.query))
            metadata["precision"] = "near"
            request.return_value = BytesIO(json.dumps(result).encode())
            self.assertEqual(self.client.post(search, {"address": metadata["text"]}).status_code, 404)

        with patch("apps.catalog.geocoding.urlopen", side_effect=TimeoutError):
            self.assertEqual(self.client.post(search, {"address": metadata["text"]}).status_code, 503)
        forbidden = HTTPError("https://geocode-maps.yandex.ru/v1/", 403, "Forbidden", None, None)
        with patch("apps.catalog.geocoding.urlopen", side_effect=forbidden):
            response = self.client.post(search, {"address": metadata["text"]})
            self.assertEqual(response.status_code, 503)
            self.assertIn("Яндекс не принял ключ Геокодера", response.json()["message"])
        with override_settings(CATALOG_WRITE_ENABLED=False):
            self.assertEqual(self.client.post(search, {"address": metadata["text"]}).status_code, 403)

    def test_author_sees_data_notice_before_submitting(self):
        self.client.force_login(self.author)
        idea = self.initiative()
        for route, args in (("create", ()), ("edit", (idea.pk,)), ("detail", (idea.pk,))):
            with self.subTest(route=route):
                response = self.client.get(self.url(route, *args))
                self.assertContains(response, "Мы связываем заявку с вашим аккаунтом")
                self.assertContains(response, "ваше отображаемое имя, текст заявки, адрес и точка объекта")
                self.assertContains(response, "Не добавляйте в заявку домашние адреса, контакты и чужие личные данные.")
                self.assertContains(response, f'href="{reverse("about")}#personal-data"')

    def test_initiative_form_renders_invalid_action_and_photo_selection(self):
        self.client.force_login(self.author)
        response = self.client.post(self.url("create"), self.data(action="publish"))
        self.assertContains(response, "Выберите, сохранить инициативу или отправить её на модерацию.")
        self.assertFalse(Initiative.objects.exists())

        idea = self.initiative()
        response = self.client.post(self.url("edit", idea.pk), self.data(remove_photos=[123], title="Замена"))
        self.assertTrue(response.context["form"].has_error("remove_photos", "invalid_choice"))
        self.assertContains(response, "errorlist")
        idea.refresh_from_db()
        self.assertNotEqual(idea.title, "Замена")

    def test_admin_manages_categories_and_deletion_keeps_initiatives(self):
        add = reverse("admin:catalog_category_add")
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.post(add, {"name": "Экология", "slug": "nature"}).status_code, 302)
        self.assertFalse(Category.objects.filter(slug="nature").exists())
        self.client.force_login(get_user_model().objects.create_user("+79140005120", is_staff=True))
        self.assertEqual(self.client.post(add, {"name": "Экология", "slug": "nature"}).status_code, 403)
        self.client.force_login(get_user_model().objects.create_user(
            "+79140005121", is_staff=True, is_superuser=True,
        ))
        invalid = self.client.post(add, {"name": "  ", "slug": "недопустимый код"})
        self.assertEqual(set(invalid.context["adminform"].form.errors), {"name", "slug"})
        slug = "городская-экология"
        self.assertRedirects(
            self.client.post(add, {"name": "Экология", "slug": slug}),
            reverse("admin:catalog_category_changelist"),
        )
        duplicate = self.client.post(add, {"name": "Экология", "slug": slug})
        self.assertEqual(set(duplicate.context["adminform"].form.errors), {"name", "slug"})
        category = Category.objects.get(slug=slug)
        published = self.initiative(status=Status.PUBLISHED, title="Двор с деревьями", category=category)
        draft = self.initiative(category=category)
        other = self.initiative(status=Status.PUBLISHED, title="Другой двор", category=self.yards)
        change = reverse("admin:catalog_category_change", args=[category.pk])
        self.assertEqual(self.client.post(change, {"name": "Озеленение", "slug": "new-slug"}).status_code, 302)
        category.refresh_from_db()
        self.assertEqual((category.name, category.slug), ("Озеленение", slug))
        self.assertContains(self.client.get(self.url("detail", published.pk)), "Озеленение")
        response = self.client.get(self.url("index"), {"topic": slug, "q": "двор"})
        self.assertContains(response, '<div class="category">Озеленение</div>', html=True)
        self.assertNotContains(response, other.title)
        self.assertIn(("topic", slug), parse_qsl(response.context["detail_query"]))

        delete = reverse("admin:catalog_category_delete", args=[category.pk])
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 302)
        self.assertFalse(Category.objects.filter(pk=category.pk).exists())
        for item, status in ((published, Status.PUBLISHED), (draft, Status.DRAFT)):
            item.refresh_from_db()
            self.assertEqual((item.category_id, item.status), (None, status))
        self.assertContains(self.client.get(self.url("detail", published.pk)), "Без категории")
        listing = self.client.get(self.url("index"))
        self.assertContains(listing, published.title)
        self.assertContains(listing, "Без категории")
        self.assertContains(listing, "Дворы")
        self.assertNotContains(listing, "Озеленение")
        self.assertIn("topic", self.client.get(self.url("index"), {"topic": slug}).context["form"].errors)

    def test_category_selection_and_validation_in_author_forms(self):
        self.client.force_login(self.author)
        create = self.url("create")
        category = Category.objects.create(slug="nature", name="Озеленение")
        self.assertContains(self.client.get(create), category.name)
        invalid = self.client.post(create, self.data(category=999999))
        self.assertEqual(invalid.context["form"].errors.as_data()["category"][0].code, "invalid_choice")
        self.assertFalse(Initiative.objects.exists())
        self.assertEqual(self.client.post(create, self.data(category=category.pk)).status_code, 302)
        initiative = Initiative.objects.get()
        self.assertEqual(initiative.category, category)
        edit = self.url("edit", initiative.pk)
        self.assertEqual(self.client.get(edit).context["form"]["category"].value(), category.pk)
        invalid = self.client.post(edit, self.data(
            category="", action="submit", address="Двор", solution="Установить фонари.",
        ))
        self.assertEqual(invalid.context["form"].errors.as_data()["category"][0].code, "required")
        initiative.refresh_from_db()
        self.assertEqual(initiative.category, category)
        self.assertEqual(self.client.post(edit, self.data(category=self.yards.pk)).status_code, 302)
        initiative.refresh_from_db()
        self.assertEqual(initiative.category, self.yards)

    def test_permissions_csrf_read_only_and_private_views(self):
        draft = self.initiative()
        pending = self.initiative(status=Status.IN_MODERATION)
        detail_url = self.url("detail", draft.pk)
        self.assertRedirects(self.client.get(self.url("create")),
                             reverse("accounts:login") + "?next=" + self.url("create"),
                             fetch_redirect_response=False)
        self.client.force_login(self.other)
        for item in (draft, pending):
            self.assertEqual(self.client.get(self.url("detail", item.pk)).status_code, 404)
            self.assertEqual(self.client.get(self.url("edit", item.pk)).status_code, 404)
            self.assertEqual(self.client.post(self.url("submit", item.pk)).status_code, 404)
            self.assertEqual(self.client.post(
                self.url("moderate", item.pk), {"action": "publish"}
            ).status_code, 403)
        self.assertNotContains(self.client.get(self.url("mine")), draft.title)
        self.assertEqual(self.client.get(self.url("queue")).status_code, 403)
        self.client.force_login(self.organizer)
        self.assertEqual(self.client.get(self.url("queue")).status_code, 403)
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertEqual(self.client.get(self.url("moderate", pending.pk)).status_code, 405)
        self.assertEqual(self.client.get(self.url("detail", pending.pk)).status_code, 200)
        self.client.force_login(self.author)
        self.assertContains(self.client.get(self.url("mine")), draft.title)
        self.assertEqual(self.client.get(self.url("submit", draft.pk)).status_code, 405)
        self.assertIn("no-store", self.client.get(detail_url).headers["Cache-Control"])
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.author)
        self.assertEqual(csrf.post(self.url("submit", draft.pk)).status_code, 403)
        with override_settings(CATALOG_WRITE_ENABLED=False):
            self.assertEqual(self.client.get(detail_url).status_code, 200)
            self.assertEqual(self.client.post(self.url("create"), self.data()).status_code, 403)
            self.assertEqual(self.client.post(self.url("submit", draft.pk)).status_code, 403)

    def test_invalid_draft_keeps_fields_and_does_not_write(self):
        self.client.force_login(self.author)
        response = self.client.post(self.url("create"), self.data(
            title="Текст остаётся", latitude="91", longitude="", territory="missing",
        ))
        self.assertContains(response, "Текст остаётся")
        for name in ("latitude", "longitude", "territory"):
            self.assertIn(name, response.context["form"].errors)
        self.assertFalse(Initiative.objects.exists())
        legacy = Initiative.objects.create(author=self.author, title="Старый черновик", description="Текст")
        self.client.post(self.url("submit", legacy.pk))
        self.assertFalse(legacy.status_events.exists())

    @override_settings(YANDEX_TILES_API_KEY="browser-test-key")
    def test_create_and_edit_use_hidden_coordinates_with_yandex_map(self):
        self.client.force_login(self.author)
        create = self.url("create")
        response = self.client.get(create)
        self.assertContains(response, 'id="initiative-map"')
        self.assertNotContains(response, 'id="open-initiative-map"')
        self.assertContains(response, 'data-tiles-key="browser-test-key"')
        self.assertContains(response, 'id="retry-initiative-map"')
        self.assertContains(response, "Выбрать точку в центре карты")
        for field in ("latitude", "longitude"):
            self.assertContains(response, f'type="hidden" name="{field}"')
            self.assertNotContains(response, f'<label for="id_{field}"')
        self.assertIn("https://tiles.api-maps.yandex.ru/v1/tiles/", response.headers["Content-Security-Policy"])
        self.assertNotIn("unpkg.com", response.headers["Content-Security-Policy"])
        self.assertNotContains(response, "https://unpkg.com/")
        self.assertNotContains(response, "https://tiles.api-maps.yandex.ru/")
        self.assertFalse(response.context["form"].is_bound)
        response = self.client.post(create, self.data(latitude="0.000000", longitude="129.732501"))
        initiative = Initiative.objects.get()
        self.assertRedirects(response, self.url("detail", initiative.pk))
        self.assertEqual((initiative.latitude, initiative.longitude), (Decimal("0"), Decimal("129.732501")))

        edit = self.url("edit", initiative.pk)
        response = self.client.get(edit)
        self.assertContains(response, 'id="initiative-map"')
        self.assertContains(response, 'value="0.000000"')
        self.assertContains(response, 'value="129.732501"')

        response = self.client.post(edit, self.data(latitude="62.030123", longitude="129.740321"))
        self.assertRedirects(response, self.url("detail", initiative.pk))
        initiative.refresh_from_db()
        self.assertEqual(
            (initiative.latitude, initiative.longitude), (Decimal("62.030123"), Decimal("129.740321")),
        )
        self.assertEqual(initiative.status, Status.DRAFT)

    @override_settings(YANDEX_TILES_API_KEY="", MAP_LOCAL_FALLBACK=False)
    def test_missing_map_key_allows_editing_a_draft_with_a_saved_point(self):
        initiative = self.initiative(status=Status.DRAFT)
        self.client.force_login(self.author)
        edit = self.url("edit", initiative.pk)
        response = self.client.get(self.url("create"))
        self.assertContains(response, "Карта недоступна.")
        self.assertNotContains(response, 'id="open-initiative-map"')
        response = self.client.get(edit)
        self.assertContains(response, "Карта недоступна.")
        self.assertNotContains(response, 'id="open-initiative-map"')
        self.assertContains(response, 'value="62.028100"')

        response = self.client.post(edit, self.data(title="Уточнённая инициатива"))
        self.assertRedirects(response, self.url("detail", initiative.pk))
        initiative.refresh_from_db()
        self.assertEqual(initiative.title, "Уточнённая инициатива")
        self.assertEqual((initiative.latitude, initiative.longitude), (Decimal("62.028100"), Decimal("129.732500")))

    def test_create_explains_citywide_scope_and_location(self):
        self.client.force_login(self.author)
        response = self.client.get(self.url("create"))
        self.assertContains(response, 'aria-describedby="id_citywide_helptext"')
        self.assertContains(response, '<label class="citywide-label" for="id_citywide">')
        self.assertContains(response, '<small class="citywide-help" id="id_citywide_helptext">')
        self.assertContains(response, "Отметьте, если предложение касается всего Якутска")
        self.assertContains(response, "На карте укажите место, связанное с предложением.")

    def test_invalid_coordinate_edit_keeps_saved_point(self):
        initiative = self.initiative(status=Status.NEEDS_REVISION)
        self.client.force_login(self.author)
        edit = self.url("edit", initiative.pk)
        for field, value, code in (
            ("latitude", "", "required"),
            ("latitude", "NaN", "invalid"),
            ("latitude", "-90.000001", "min_value"),
            ("longitude", "180.000001", "max_value"),
            ("longitude", "29.1234567", "max_decimal_places"),
        ):
            with self.subTest(field=field, value=value):
                response = self.client.post(edit, self.data(**{field: value}))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["form"].errors.as_data()[field][0].code, code)
                self.assertContains(response, "Укажите местоположение объекта на карте.")
        initiative.refresh_from_db()
        self.assertEqual((initiative.latitude, initiative.longitude), (Decimal("62.028100"), Decimal("129.732500")))
        self.assertEqual(initiative.status, Status.NEEDS_REVISION)

    def test_database_rejects_partial_and_invalid_coordinates(self):
        for latitude, longitude in ((None, 20), (91, 20), (20, -181)):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.initiative(latitude=latitude, longitude=longitude)


class CheckpointAuthoringTests(CheckpointCase):
    def test_ai_access_and_preservation(self):
        url = reverse("catalog:suggestion")
        category = Category.objects.get(slug="light")
        fields = {
            "category": category.pk, "description": "Темнеет у входа во двор", "title": "Освещение входа",
            "solution": "Проверить два фонаря", "address": "Вымышленная улица", "latitude": "62.028100",
        }
        before = Initiative.objects.count()
        with override_settings(AI_BACKEND="off"):
            self.assertEqual(self.client.post(url, fields).status_code, 403)
        with override_settings(AI_BACKEND="example"):
            response = self.client.post(url, fields)
            self.assertContains(response, "Демонстрационный пример — ИИ не вызывается")
            self.assertContains(response, fields["description"])
            self.assertEqual(response.context["form"]["category"].value(), str(fields["category"]))
        with override_settings(AI_BACKEND="local", AI_MODEL="test"), patch(
            "apps.ai.ollama.HTTPConnection",
        ) as connection:
            transport = connection.return_value
            transport.request.side_effect = TimeoutError
            response = self.client.post(url, fields)
            self.assertContains(response, "Можно продолжить вручную")
            self.assertContains(response, fields["description"])
            self.assertContains(response, fields["solution"])
            prompt = json.loads(transport.request.call_args.args[2])["prompt"]
            draft = json.loads(prompt.split("\nЧерновик:\n", 1)[1])
            self.assertEqual(draft, {
                "категория": category.name, "название": fields["title"],
                "описание проблемы": fields["description"], "предлагаемое решение": fields["solution"],
            })
            self.assertNotIn(fields["address"], prompt)
            self.assertNotIn(fields["latitude"], prompt)
            self.assertNotIn(self.user.phone, prompt)
            transport.request.side_effect = None
            transport.getresponse.return_value.status = 200
            transport.getresponse.return_value.read.return_value = b'{"done":true,"response":"<b>idea</b>"}'
            self.assertContains(self.client.post(url, fields), "&lt;b&gt;idea&lt;/b&gt;")
        self.assertEqual(Initiative.objects.count(), before)

    @override_settings(AI_BACKEND="local")
    def test_local_ai_requires_a_problem_description(self):
        create = self.client.get(reverse("catalog:create"))
        self.assertContains(create, "локальная модель прочитает название, описание проблемы")
        with patch("apps.catalog.assistant.OllamaClient") as client:
            response = self.client.post(
                reverse("catalog:suggestion"),
                {"category": Category.objects.get(slug="light").pk, "title": "Двор", "description": "   "},
                HTTP_ACCEPT="application/json",
            )
        self.assertEqual(response.json(), {
            "advice": "", "message": "Опишите проблему своими словами, чтобы получить подсказку.",
        })
        client.assert_not_called()

    @override_settings(AI_BACKEND="example")
    def test_new_category_uses_generic_ai_example(self):
        category = Category.objects.create(slug="nature", name="Природа")
        response = self.client.post(
            reverse("catalog:suggestion"), {"category": category.pk}, HTTP_ACCEPT="application/json",
        )
        self.assertIn("Предлагаю улучшить городской объект.", response.json()["advice"])
