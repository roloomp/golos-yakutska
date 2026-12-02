from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import User

from .models import Category, Initiative, Territory


class DirectoryAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.editor = User.objects.create_user("+79141115001", is_staff=True)
        cls.reader = User.objects.create_user("+79141115002", is_staff=True)
        cls.resident = User.objects.create_user("+79141115003")
        for model in ("territory", "category"):
            permissions = Permission.objects.filter(content_type__app_label="catalog", content_type__model=model)
            cls.editor.user_permissions.add(*permissions)
            cls.reader.user_permissions.add(permissions.get(codename=f"view_{model}"))

    def setUp(self):
        self.client.force_login(self.editor)

    def url(self, model, action, pk=None):
        return reverse(f"admin:catalog_{model}_{action}", args=[pk] if pk is not None else [])

    def test_staff_with_view_permission_cannot_modify_either_directory(self):
        self.client.force_login(self.reader)
        for directory, key in ((Territory, "gagarinsky"), (Category, Category.objects.get(slug="yards").pk)):
            model = directory._meta.model_name
            with self.subTest(model=model):
                self.assertEqual(self.client.get(self.url(model, "changelist")).status_code, 200)
                self.assertEqual(self.client.get(self.url(model, "change", key)).status_code, 200)
                self.assertEqual(self.client.post(self.url(model, "add")).status_code, 403)
                self.assertEqual(self.client.post(self.url(model, "change", key)).status_code, 403)
                self.assertEqual(self.client.post(self.url(model, "delete", key), {"post": "yes"}).status_code, 403)
                self.client.post(self.url(model, "changelist"), {
                    "action": "delete_selected", ACTION_CHECKBOX_NAME: [key], "post": "yes",
                })
                self.assertTrue(directory.objects.filter(pk=key).exists())
        self.client.force_login(self.resident)
        for model in ("territory", "category"):
            self.assertEqual(self.client.get(self.url(model, "changelist")).status_code, 302)

    def test_territory_creation_validation_and_edit_preserve_stable_key(self):
        add = self.url("territory", "add")
        for key, name, errors in (
            ("citywide", "Район", {"key"}),
            ("площадь", "Район", {"key"}),
            ("gagarinsky", "Район", {"key"}),
            ("valid-code", " ", {"name"}),
            ("v" * 49, "я" * 121, {"key", "name"}),
        ):
            with self.subTest(key=key):
                invalid = self.client.post(add, {"key": key, "name": name})
                self.assertEqual(set(invalid.context["adminform"].form.errors), errors)
        key = "test-district"
        listing = self.url("territory", "changelist")
        self.assertRedirects(self.client.post(add, {"key": key, "name": "  Новый округ  "}), listing)
        territory = Territory.objects.get(pk=key)
        self.assertEqual(territory.name, "Новый округ")
        initiative = Initiative.objects.create(
            author=self.resident, title="Уютный двор", territory=territory, status=Initiative.Status.PUBLISHED,
        )
        self.resident.territory = territory
        self.resident.save(update_fields=["territory"])

        edit = self.url("territory", "change", key)
        self.assertRedirects(self.client.post(edit, {"key": "other-code", "name": "Северный округ"}), listing)
        initiative.refresh_from_db()
        self.resident.refresh_from_db()
        self.assertFalse(Territory.objects.filter(pk="other-code").exists())
        self.assertEqual(self.resident.territory_id, key)
        self.assertEqual((initiative.territory_id, initiative.territory.name), (key, "Северный округ"))
        index = reverse("catalog:index")
        response = self.client.get(index, {"territory": key})
        self.assertContains(response, initiative.title)
        self.assertContains(response, "Северный округ")

    def test_used_territory_is_protected_and_unused_territory_clears_preference(self):
        used = Territory.objects.create(key="used", name="Связанный округ")
        free = Territory.objects.create(key="free", name="Свободный округ")
        initiative = Initiative.objects.create(
            author=self.resident, title="Личный черновик автора", territory=used,
        )
        self.resident.territory = free
        self.resident.save(update_fields=["territory"])
        listing = self.url("territory", "changelist")
        for response in (
            self.client.post(self.url("territory", "delete", used.pk), {"post": "yes"}),
            self.client.post(listing, {
                "action": "delete_selected", ACTION_CHECKBOX_NAME: [used.pk, free.pk], "post": "yes",
            }),
        ):
            self.assertContains(response, "Инициативы, которым назначена одна из выбранных территорий.")
            self.assertNotContains(response, initiative.title)
        self.assertTrue(Territory.objects.filter(pk=used.pk).exists())
        self.assertTrue(Territory.objects.filter(pk=free.pk).exists())
        self.assertRedirects(self.client.post(self.url("territory", "delete", free.pk), {"post": "yes"}), listing)
        self.assertFalse(Territory.objects.filter(pk=free.pk).exists())
        self.resident.refresh_from_db()
        initiative.refresh_from_db()
        self.assertIsNone(self.resident.territory_id)
        self.assertEqual(initiative.territory_id, used.pk)

    def test_category_deletion_explains_effect_and_bulk_delete_only_clears_category(self):
        category = Category.objects.create(slug="trial", name="Городские сады")
        second = Category.objects.create(slug="trial-two", name="Озеленение")
        initiative = Initiative.objects.create(
            author=self.resident, category=category, territory_id="gagarinsky", status=Initiative.Status.PUBLISHED,
        )
        single = self.url("category", "delete", category.pk)
        listing = self.url("category", "changelist")
        selection = {"action": "delete_selected", ACTION_CHECKBOX_NAME: [category.pk, second.pk]}
        for confirmation in (self.client.get(single), self.client.post(listing, {**selection, "index": "0"})):
            self.assertContains(confirmation, "Поле категории у связанных инициатив будет очищено.")
        self.assertRedirects(self.client.post(listing, {**selection, "post": "yes"}), listing)
        self.assertFalse(Category.objects.filter(pk__in=[category.pk, second.pk]).exists())
        initiative.refresh_from_db()
        self.assertIsNone(initiative.category_id)
        self.assertEqual((initiative.territory_id, initiative.status), ("gagarinsky", Initiative.Status.PUBLISHED))
