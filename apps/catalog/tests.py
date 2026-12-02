import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from urllib.parse import parse_qsl

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DEFAULT_DB_ALIAS, IntegrityError, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.polls import services as polls
from apps.polls.models import Vote, VotingRound

from . import services
from .models import Category, Comment, Favorite, Initiative, StatusEvent, Territory

Status = Initiative.Status


def user(number, role=Role.RESIDENT):
    return get_user_model().objects.create_user(phone=f"+79141110{number:03}", role=role)


@override_settings(CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True)
class CatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = user(1)
        cls.other = user(2)
        cls.moderator = user(3, Role.MODERATOR)
        cls.organizer = user(4, Role.ORGANIZER)
        cls.territory = Territory.objects.get(pk="avtodorozhny")
        cls.second_territory = Territory.objects.get(pk="gagarinsky")
        cls.yards = Category.objects.get(slug="yards")
        cls.transport = Category.objects.get(slug="transport")

    def url(self, name, pk=None):
        return reverse(f"catalog:{name}", args=[pk] if pk is not None else [])

    def data(self, **kwargs):
        return {
            "title": "Освещение двора",
            "description": "Установить фонари во дворе.",
            "territory": self.territory.pk,
            "latitude": "62.028100",
            "longitude": "129.732500",
            **kwargs,
        }

    def initiative(self, *, status=Status.DRAFT, **kwargs):
        fields = self.data(**kwargs)
        fields["territory_id"] = fields.pop("territory")
        return Initiative.objects.create(author=self.author, status=status, **fields)

    def catalog_round(self, initiative, state, *, count=None):
        now = timezone.now()
        round_ = polls.create_draft(
            organizer=self.organizer, initiative=initiative, question="Поддерживаете инициативу?",
            organizer_name="Тестовый организатор", demo_review=True, purpose="Сбор мнений",
            results_use="Подготовить сводку", starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
        )
        round_.state = state
        if count is not None:
            round_.published_counts = {str(round_.options.first().pk): count}
        round_.save(update_fields=["state", "published_counts"])
        return round_

    def test_catalog_and_poll_list_query_counts_do_not_grow_with_rows(self):
        for start, size in ((0, 1), (1, 5)):
            for _ in range(start, size):
                idea = self.initiative(status=Status.PUBLISHED)
                self.catalog_round(idea, VotingRound.State.OPEN)
                Comment.objects.create(initiative=idea, author=self.author, state=Comment.State.APPROVED)
                Comment.objects.create(initiative=idea, author=self.author, state=Comment.State.PENDING)
            with self.subTest(size=size):
                with self.assertNumQueries(5):
                    catalog = self.client.get(self.url("index"))
                with self.assertNumQueries(3):
                    voting = self.client.get(reverse("polls:index"))
                self.assertEqual([item["comment_count"] for item in catalog.context["page"]], [1] * size)
                self.assertEqual(len(voting.context["rounds"]), size)

    def test_detail_queries_do_not_grow_with_rounds_and_comments(self):
        idea = self.initiative(status=Status.PUBLISHED, category=self.yards)
        url = self.url("detail", idea.pk)
        self.client.force_login(self.other)
        live = self.catalog_round(idea, VotingRound.State.OPEN)
        Vote.objects.create(round=live, account=self.other, option=live.options.first())
        first = Comment.objects.create(
            initiative=idea, author=self.author, state=Comment.State.APPROVED, text="Первый комментарий",
        )
        with self.assertNumQueries(11):
            initial = self.client.get(url)
        self.assertEqual(len(initial.context["rounds"]), 1)

        other_live = self.catalog_round(idea, VotingRound.State.OPEN)
        frozen = self.catalog_round(idea, VotingRound.State.RESULTS_PUBLISHED, count=7)
        legacy = self.catalog_round(idea, VotingRound.State.RESULTS_PUBLISHED)
        Vote.objects.create(round=legacy, account=self.author, option=legacy.options.first())
        Comment.objects.bulk_create(
            Comment(initiative=idea, author=self.author, state=Comment.State.APPROVED, text=f"Комментарий {index}")
            for index in range(4)
        )
        with self.assertNumQueries(11):
            expanded = self.client.get(url)
        rounds = {round_["round_id"]: round_ for round_ in expanded.context["rounds"]}
        self.assertEqual({pk: row["participants"] for pk, row in rounds.items()}, {
            live.pk: 1, other_live.pk: 0, frozen.pk: 7, legacy.pk: 1,
        })
        self.assertEqual([pk for pk, row in rounds.items() if row["participation"]["hasVoted"]], [live.pk])
        self.assertIsNotNone(rounds[frozen.pk]["summary"])
        self.assertIsNone(rounds[legacy.pk]["summary"])
        self.assertEqual(len(expanded.context["comments"]), 5)

        with self.assertNumQueries(10):
            focused = self.client.get(reverse("catalog:comment_detail", args=[idea.pk, first.pk]))
        self.assertContains(focused, first.text)
        self.assertContains(focused, self.yards.name)
        self.assertEqual(len(focused.context["comments"]), 1)

    def test_moderation_history_queries_do_not_grow_with_events(self):
        idea = self.initiative(status=Status.IN_MODERATION)
        self.client.force_login(self.moderator)
        for start, size in ((0, 1), (1, 4)):
            StatusEvent.objects.bulk_create(
                StatusEvent(
                    initiative=idea, actor=self.moderator, previous_status=Status.IN_MODERATION,
                    next_status=Status.NEEDS_REVISION, reason=f"Причина возврата {index}",
                )
                for index in range(start, size)
            )
            with self.subTest(size=size):
                with self.assertNumQueries(6):
                    page = self.client.get(self.url("detail", idea.pk))
                self.assertEqual(len(page.context["events"]), size)
                self.assertContains(page, self.moderator.public_name)

    def test_migrations_load_exact_territory_names(self):
        data = json.loads(Path(settings.BASE_DIR, "data/source/data_Yakutsk.json").read_text(encoding="utf-8"))
        self.assertEqual(
            dict(Territory.objects.values_list("key", "name")),
            {item["value"]: item["label"] for item in data["districts"]},
        )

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

    def test_submit_return_edit_resubmit_publish(self):
        self.client.force_login(self.author)
        response = self.client.post(
            self.url("create"), self.data(author=self.other.pk, status=Status.PUBLISHED)
        )
        initiative = Initiative.objects.get()
        detail_url = self.url("detail", initiative.pk)
        self.assertRedirects(response, detail_url)
        self.assertEqual((initiative.author_id, initiative.status), (self.author.pk, Status.DRAFT))
        self.assertContains(self.client.get(detail_url), "Перед отправкой на модерацию")
        self.assertEqual(Client().get(detail_url).status_code, 404)
        submit_url = self.url("submit", initiative.pk)
        response = self.client.post(submit_url, follow=True)
        self.assertContains(response, "Идея отправлена на модерацию.")
        self.assertEqual(Client().get(detail_url).status_code, 404)
        self.assertEqual(self.client.post(self.url("edit", initiative.pk), self.data()).status_code, 403)

        self.client.force_login(self.moderator)
        self.assertContains(self.client.get(self.url("queue")), initiative.title)
        moderation_url = self.url("moderate", initiative.pk)
        pending = self.client.get(detail_url)
        first_submission = pending.context["moderation_form"]["submission_id"].value()
        invalid = self.client.post(moderation_url, {
            "action": "return", "reason": "   ", "submission_id": first_submission,
        })
        self.assertContains(invalid, "Укажите причину возврата.", status_code=400)
        self.client.post(moderation_url, {
            "action": "return", "reason": "Уточните место.", "submission_id": first_submission,
        })
        history = self.client.get(detail_url)
        self.assertContains(history, "История модерации")
        self.assertContains(history, "Возвращена на доработку")
        self.assertContains(history, self.moderator.public_name)
        self.assertContains(history, "Уточните место.")
        reviewed_at = timezone.localtime(initiative.status_events.first().created_at)
        self.assertContains(history, reviewed_at.strftime("%d.%m.%Y %H:%M"))
        self.assertIsNone(history.context["moderation_form"])
        self.assertEqual(Client().get(detail_url).status_code, 404)

        self.client.force_login(self.author)
        returned = self.client.get(detail_url)
        self.assertContains(returned, "Уточните место.")
        self.assertContains(returned, "Отправить на модерацию повторно")
        edit_url = self.url("edit", initiative.pk)
        self.assertContains(self.client.get(edit_url), "Отправить на модерацию повторно")
        response = self.client.post(edit_url, self.data(
            title="Фонари во дворе", action="submit", category=Category.objects.get(slug="light").pk,
            address="Двор", solution="Поставить фонари.",
        ))
        self.assertRedirects(response, detail_url)
        # A retry cannot add another submission event.
        self.client.post(submit_url)

        self.client.force_login(self.moderator)
        pending = self.client.get(detail_url)
        self.assertContains(pending, "Повторно отправлена на модерацию")
        new_submission = pending.context["moderation_form"]["submission_id"].value()
        self.assertNotEqual(first_submission, new_submission)
        stale = self.client.post(moderation_url, {"action": "publish", "submission_id": first_submission}, follow=True)
        self.assertContains(stale, "Данные о подаче изменились.")
        initiative.refresh_from_db()
        self.assertEqual(initiative.status, Status.IN_MODERATION)
        self.assertRedirects(self.client.post(moderation_url, {
            "action": "publish", "submission_id": new_submission, "reason": "Точка уточнена.",
        }), detail_url)
        history = self.client.get(detail_url)
        self.assertContains(history, "Точка уточнена.")
        self.assertNotContains(history, self.moderator.phone)
        self.client.post(moderation_url, {"action": "return", "reason": "Другая причина."})
        self.assertNotContains(self.client.get(self.url("queue")), "Фонари во дворе")
        initiative.refresh_from_db()
        self.assertEqual(initiative.status, Status.PUBLISHED)
        self.assertEqual(list(initiative.status_events.order_by("pk").values_list(
            "previous_status", "next_status", "actor_id", "reason"
        )), [
            (Status.DRAFT, Status.IN_MODERATION, self.author.pk, ""),
            (Status.IN_MODERATION, Status.NEEDS_REVISION, self.moderator.pk, "Уточните место."),
            (Status.NEEDS_REVISION, Status.IN_MODERATION, self.author.pk, ""),
            (Status.IN_MODERATION, Status.PUBLISHED, self.moderator.pk, "Точка уточнена."),
        ])
        public = Client().get(detail_url)
        self.assertContains(public, "Фонари во дворе")
        self.assertNotContains(public, "Уточните место.")
        self.assertNotContains(public, "История статусов")
        self.assertNotContains(public, "История модерации")
        self.assertNotContains(public, "Точка уточнена.")
        self.assertNotContains(public, self.author.phone)
        self.assertNotContains(public, self.moderator.phone)
        self.client.force_login(self.author)
        self.assertNotContains(self.client.get(detail_url), "Точка уточнена.")
        self.assertEqual(self.client.post(self.url("edit", initiative.pk), self.data()).status_code, 403)
        self.assertEqual(self.client.post(submit_url).status_code, 302)
        self.assertEqual(initiative.status_events.count(), 4)

    def test_queue_search_status_filters_and_submission_order(self):
        queue = self.url("queue")
        late = self.initiative(title="Свет в парке", description="Нужны ФОНАРИ")
        early = self.initiative(title="Фонари на площади")
        legacy = self.initiative(status=Status.IN_MODERATION, title="Фонари без даты")
        returned = self.initiative(status=Status.NEEDS_REVISION, title="Двор", address="Улица ФОНАРИ")
        published = self.initiative(status=Status.PUBLISHED, title="Фонари у школы")
        self.initiative(title="Фонари в черновике")
        own = self.initiative(status=Status.IN_MODERATION, title="Фонари модератора")
        Initiative.objects.filter(pk=own.pk).update(author=self.moderator)
        now = timezone.now()
        with patch("django.utils.timezone.now", return_value=now - timedelta(days=2)):
            self.assertIsNone(services.submit(late.pk, self.author))
        with patch("django.utils.timezone.now", return_value=now - timedelta(days=1)):
            self.assertIsNone(services.submit(early.pk, self.author))
            self.assertIsNone(services.moderate(late.pk, self.moderator, "return", "Уточните адрес."))
        with patch("django.utils.timezone.now", return_value=now):
            self.assertIsNone(services.submit(late.pk, self.author))

        self.client.force_login(self.moderator)
        response = self.client.get(queue, {"q": " фОнАрИ "})
        self.assertEqual([item["id"] for item in response.context["items"]], [early.pk, late.pk, legacy.pk])
        self.assertEqual(list(response.context["items"])[1]["submitted_at"], now)
        self.assertContains(response, "Дата отправки неизвестна")
        response = self.client.get(queue, {"q": "фонари", "sort": "newest"})
        self.assertEqual([item["id"] for item in response.context["items"]], [late.pk, early.pk, legacy.pk])
        for item, status in ((returned, Status.NEEDS_REVISION), (published, Status.PUBLISHED)):
            response = self.client.get(queue, {"q": "фонари", "status": status})
            self.assertEqual([row["id"] for row in response.context["items"]], [item.pk])
            self.assertIsNone(self.client.get(self.url("detail", item.pk)).context["moderation_form"])
        invalid = self.client.get(queue, {"status": Status.DRAFT})
        self.assertIn("status", invalid.context["filter_form"].errors)
        self.assertContains(invalid, "Нет заявок по выбранным фильтрам")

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

    def test_moderator_cannot_publish_draft_directly(self):
        draft = self.initiative()
        self.client.force_login(self.moderator)
        self.assertNotContains(self.client.get(self.url("queue")), draft.title)
        self.client.post(self.url("moderate", draft.pk), {"action": "publish"})
        self.assertFalse(draft.status_events.exists())
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.DRAFT)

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

    def test_create_and_edit_use_the_same_coordinate_fields_as_the_map(self):
        self.client.force_login(self.author)
        create = self.url("create")
        response = self.client.get(create)
        self.assertContains(response, 'id="initiative-map"')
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
                self.assertContains(response, 'id="initiative-map"')
        initiative.refresh_from_db()
        self.assertEqual((initiative.latitude, initiative.longitude), (Decimal("62.028100"), Decimal("129.732500")))
        self.assertEqual(initiative.status, Status.NEEDS_REVISION)

    def test_database_rejects_partial_and_invalid_coordinates(self):
        for latitude, longitude in ((None, 20), (91, 20), (20, -181)):
            with self.subTest(latitude=latitude, longitude=longitude):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.initiative(latitude=latitude, longitude=longitude)

    def test_search_and_territory_filter_hide_unpublished_and_keep_back_link(self):
        published = self.initiative(status=Status.PUBLISHED, title="Свет на площади", description="Новые ФОНАРИ")
        other_territory = self.initiative(
            status=Status.PUBLISHED, title="ФОНАРИ у школы", territory=self.second_territory.pk,
        )
        self.initiative(title="ФОНАРИ скрытая заявка")
        listing = self.url("index")
        response = self.client.get(listing, {"q": "фонари", "territory": self.territory.pk})
        self.assertContains(response, published.title)
        self.assertNotContains(response, other_territory.title)
        self.assertNotContains(response, "скрытая заявка")
        self.assertContains(response, self.url("detail", published.pk) + "?q=")
        detail = self.client.get(self.url("detail", published.pk), {"q": "фонари", "territory": self.territory.pk})
        self.assertContains(detail, listing + "?q=")
        empty = self.client.get(listing, {"q": "нет такого"})
        self.assertContains(empty, "По этим фильтрам ничего не найдено")
        invalid = self.client.get(listing, {"territory": "missing"})
        self.assertNotContains(invalid, published.title)
        self.assertIn("territory", invalid.context["form"].errors)

    def test_empty_catalog_and_pagination(self):
        listing = self.url("index")
        self.initiative()
        self.assertContains(self.client.get(listing), "Пока нет опубликованных инициатив")
        for index in range(21):
            self.initiative(status=Status.PUBLISHED, title=f"Двор {index:02}")
        page_one = self.client.get(listing, {"q": "Двор"})
        self.assertContains(page_one, "Двор 20")
        self.assertNotContains(page_one, "Двор 00")
        page_two = self.client.get(listing, {"q": "Двор", "page": "2"})
        self.assertContains(page_two, "Двор 00")
        self.assertContains(page_two, "&amp;page=2")

    def test_catalog_filters_separately_and_in_combination(self):
        first = self.initiative(status=Status.PUBLISHED, title="Ёлки на площади", category=self.yards)
        second = self.initiative(
            status=Status.PUBLISHED, title="Сквер", description="Посадить ЁЛКИ",
            territory=self.second_territory.pk, category=self.yards,
        )
        third = self.initiative(status=Status.PUBLISHED, title="Парковка", category=self.transport)
        self.catalog_round(first, VotingRound.State.OPEN)
        self.catalog_round(third, VotingRound.State.OPEN)
        self.catalog_round(second, VotingRound.State.DRAFT)

        for params, expected in (
            ({"q": "ёлки"}, {first.pk, second.pk}),
            ({"territory": self.territory.pk}, {first.pk, third.pk}),
            ({"topic": "yards"}, {first.pk, second.pk}),
            ({"voting": "open"}, {first.pk, third.pk}),
            ({"voting": "discussion"}, {second.pk}),
            ({"q": "ёлки", "territory": self.territory.pk, "topic": "yards", "voting": "open"}, {first.pk}),
        ):
            with self.subTest(params=params):
                response = self.client.get(self.url("index"), params)
                self.assertEqual({row["id"] for row in response.context["page"]}, expected)

    def test_catalog_sorts_by_actual_date_and_published_vote_totals(self):
        first = self.initiative(status=Status.PUBLISHED)
        second = self.initiative(status=Status.PUBLISHED)
        third = self.initiative(status=Status.PUBLISHED)
        Initiative.objects.filter(pk=second.pk).update(created_at=first.created_at - timedelta(days=1))
        Initiative.objects.filter(pk=third.pk).update(created_at=None)
        self.catalog_round(first, VotingRound.State.RESULTS_PUBLISHED, count=2)
        self.catalog_round(second, VotingRound.State.RESULTS_PUBLISHED, count=1)
        self.catalog_round(second, VotingRound.State.RESULTS_PUBLISHED, count=2)
        open_round = self.catalog_round(third, VotingRound.State.OPEN)
        option = open_round.options.first()
        for account in (self.author, self.other, self.organizer, self.moderator):
            Vote.objects.create(round=open_round, option=option, account=account)
        for _ in range(2):
            Comment.objects.create(initiative=first, author=self.author, state=Comment.State.APPROVED, text="Мнение")

        for sort, expected in (
            ("", [first.pk, second.pk, third.pk]),
            ("oldest", [second.pk, first.pk, third.pk]),
            ("votes", [second.pk, first.pk, third.pk]),
        ):
            with self.subTest(sort=sort):
                response = self.client.get(self.url("index"), {"sort": sort})
                self.assertEqual([row["id"] for row in response.context["page"]], expected)

    def test_catalog_pagination_retains_combined_parameters(self):
        listing = self.url("index")
        params = {
            "q": "Двор", "territory": self.territory.pk, "topic": "yards", "voting": "discussion", "sort": "oldest",
        }
        ids = [self.initiative(status=Status.PUBLISHED, category=self.yards).pk for _ in range(21)]
        first = self.client.get(listing, params)
        query = first.context["query_string"]
        self.assertEqual(dict(parse_qsl(query)), params)
        self.assertContains(first, f'?{query.replace("&", "&amp;")}&amp;page=2')
        self.assertEqual([row["id"] for row in first.context["page"]], ids[:20])
        second = self.client.get(f"{listing}?{query}&page=2")
        self.assertEqual(second.context["page"].number, 2)
        self.assertEqual([row["id"] for row in second.context["page"]], ids[20:])
        detail = self.client.get(f'{self.url("detail", ids[-1])}?{second.context["detail_query"]}')
        self.assertEqual(detail.context["back_url"], f"{listing}?{query}&page=2")
        invalid_page = self.client.get(listing, {**params, "page": "invalid"})
        self.assertEqual(invalid_page.context["page"].number, 1)

    def test_catalog_invalid_choices_show_errors(self):
        self.initiative(status=Status.PUBLISHED)
        for field in ("territory", "topic", "voting", "sort"):
            with self.subTest(field=field):
                response = self.client.get(self.url("index"), {field: "invalid"})
                self.assertEqual(response.context["form"].errors.as_data()[field][0].code, "invalid_choice")
                self.assertContains(response, 'role="alert"')
                self.assertFalse(response.context["page"].object_list)

    def test_cabinet_requires_login(self):
        idea = self.initiative(status=Status.PUBLISHED)
        login = reverse("accounts:login")
        for name in ("mine", "favorites"):
            with self.subTest(name=name):
                url = self.url(name)
                self.assertRedirects(self.client.get(url), f"{login}?next={url}")
        url = self.url("favorite", idea.pk)
        self.assertRedirects(self.client.post(url, {"action": "add"}), f"{login}?next={url}")
        self.assertFalse(Favorite.objects.exists())

    def test_cabinet_groups_only_own_initiatives_and_shows_active_voting(self):
        ideas = [self.initiative(status=state, title=f"Своя инициатива {state}") for state in Status]
        published = next(idea for idea in ideas if idea.status == Status.PUBLISHED)
        self.catalog_round(published, VotingRound.State.OPEN)
        outsider = self.initiative(status=Status.PUBLISHED, title="Чужая инициатива")
        Initiative.objects.filter(pk=outsider.pk).update(author=self.other)

        self.client.force_login(self.author)
        response = self.client.get(self.url("mine"), {"account": self.other.pk})
        self.assertIn("no-store", response.headers["Cache-Control"])
        groups = dict(response.context["groups"])
        for idea in ideas:
            with self.subTest(state=idea.status):
                self.assertEqual(groups[idea.get_status_display()], [{
                    "id": idea.pk, "title": idea.title, "status": idea.status, "voting": idea.pk == published.pk,
                }])
                self.assertContains(response, idea.title)
        self.assertNotContains(response, outsider.title)
        self.assertContains(response, "Идёт голосование")
        self.assertContains(response, self.url("favorites"))
        self.assertContains(response, reverse("accounts:profile"))

    def test_favorites_add_remove_and_update_voting_status(self):
        idea = self.initiative(status=Status.PUBLISHED)
        round_ = self.catalog_round(idea, VotingRound.State.OPEN)
        detail = self.url("detail", idea.pk)
        action = self.url("favorite", idea.pk)
        listing = self.url("favorites")
        self.client.force_login(self.author)
        self.assertContains(self.client.get(detail), "Добавить в избранное")
        self.assertEqual(self.client.get(action).status_code, 405)
        for _ in range(2):
            self.assertRedirects(self.client.post(action, {"action": "add"}), detail)
        self.assertEqual(Favorite.objects.filter(account=self.author, initiative=idea).count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Favorite.objects.create(account=self.author, initiative=idea)
        self.assertContains(self.client.get(detail), "Убрать из избранного")
        response = self.client.get(listing)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertContains(response, idea.title)
        self.assertContains(response, "Опубликовано")
        self.assertContains(response, "Идёт голосование")

        VotingRound.objects.filter(pk=round_.pk).update(state=VotingRound.State.CLOSED)
        self.assertContains(self.client.get(listing), "Без активного голосования")
        for _ in range(2):
            self.assertRedirects(self.client.post(action, {"action": "remove", "source": "favorites"}), listing)
        self.assertFalse(Favorite.objects.exists())
        self.assertContains(self.client.get(listing), "В избранном пока нет инициатив")

    def test_favorites_are_private_and_reject_unpublished_initiatives(self):
        idea = self.initiative(status=Status.PUBLISHED, title="Сохранённая идея")
        draft = self.initiative(title="Закрытая идея")
        Favorite.objects.create(account=self.author, initiative=idea)
        action = self.url("favorite", idea.pk)
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(self.url("favorites"), {"account": self.author.pk}), idea.title)
        self.assertContains(self.client.get(self.url("detail", idea.pk)), "Добавить в избранное")
        self.client.post(action, {"action": "remove", "account": self.author.pk})
        self.assertTrue(Favorite.objects.filter(account=self.author, initiative=idea).exists())
        self.assertEqual(self.client.post(self.url("favorite", draft.pk), {"action": "add"}).status_code, 404)
        self.assertFalse(Favorite.objects.filter(account=self.other).exists())

        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.other)
        self.assertEqual(csrf.post(action, {"action": "add"}).status_code, 403)
        with override_settings(CATALOG_WRITE_ENABLED=False):
            self.assertEqual(self.client.post(action, {"action": "add"}).status_code, 403)
        self.assertFalse(Favorite.objects.filter(account=self.other).exists())

    def test_card_reuses_poll_endpoint_and_shows_only_published_results(self):
        initiative = self.initiative(status=Status.PUBLISHED)
        start = timezone.now() + timedelta(hours=1)

        def create_round(question):
            return polls.create_draft(
                organizer=self.organizer, initiative=initiative, question=question,
                organizer_name="Тестовый организатор", demo_review=True, purpose="Сбор мнений",
                results_use="Подготовить сводку", starts_at=start, ends_at=start + timedelta(hours=1),
            )

        round_ = create_round("Поставить фонари?")
        create_round("Скрытый черновик голосования")
        self.assertIsNone(polls.transition(round_id=round_.pk, organizer=self.organizer, action="schedule"))
        detail = self.url("detail", initiative.pk)
        self.author.gosuslugi_linked_at = timezone.now()
        self.author.save(update_fields=["gosuslugi_linked_at"])
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.author)
        target = f"{detail}#round-{round_.pk}"
        with patch("apps.polls.services.timezone.now", return_value=start):
            response = browser.get(detail)
            self.assertContains(response, "Поставить фонари?")
            self.assertNotContains(response, "Скрытый черновик голосования")
            self.assertContains(response, "Проголосовать")
            self.assertContains(Client().get(detail), "Войти, чтобы голосовать")
            self.assertContains(response, f'data-detail-url="{target}"')
            vote_url = reverse("polls:vote", args=[round_.pk])
            self.assertContains(response, 'name="csrfmiddlewaretoken"')
            data = {
                "option": round_.options.first().pk,
                "return_to": "initiative",
                "csrfmiddlewaretoken": browser.cookies["csrftoken"].value,
            }
            self.assertRedirects(browser.post(vote_url, data), target)
            repeat = browser.post(vote_url, data, HTTP_ACCEPT="application/json")
            self.assertEqual(repeat.json()["code"], "ALREADY_VOTED")
            self.assertContains(browser.get(detail), "Вы уже голосовали")
            self.assertEqual(Vote.objects.filter(round=round_).count(), 1)
        with patch("apps.polls.services.timezone.now", return_value=round_.ends_at):
            for action in ("sync", "publish"):
                self.assertContains(Client().get(detail), "Итоги ещё не опубликованы")
                self.assertIsNone(polls.transition(
                    round_id=round_.pk, organizer=self.organizer, action=action,
                ))
        result = Client().get(detail)
        self.assertContains(result, "Участников: 1")
        self.assertNotContains(result, self.author.phone)
        initiative.refresh_from_db()
        self.assertEqual(initiative.status, Status.PUBLISHED)


@override_settings(CATALOG_WRITE_ENABLED=True)
class CatalogConcurrencyTests(TransactionTestCase):
    def test_two_moderators_cannot_both_decide_the_same_submission(self):
        author = user(1)
        first = user(2, Role.MODERATOR)
        second = user(3, Role.MODERATOR)
        initiative = Initiative.objects.create(
            author=author, title="Заявка", description="Описание", status=Status.IN_MODERATION,
        )
        barrier = Barrier(2, timeout=5)

        def decide(moderator, action):
            try:
                barrier.wait()
                return services.moderate(initiative.pk, moderator, action, "Уточните место.")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            publish = pool.submit(decide, first, "publish")
            send_back = pool.submit(decide, second, "return")
            results = (publish.result(timeout=10), send_back.result(timeout=10))

        self.assertEqual(results.count(None), 1)
        event = initiative.status_events.get()
        initiative.refresh_from_db()
        self.assertEqual(initiative.status, event.next_status)
        self.assertEqual(event.previous_status, Status.IN_MODERATION)


class CategoryMigrationTests(TransactionTestCase):
    def test_existing_topic_assignments_are_migrated(self):
        previous = [("catalog", "0009_submission_event_index")]
        connection = connections[DEFAULT_DB_ALIAS]
        author = user(1)
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        executor.migrate(previous)
        old_model = executor.loader.project_state(previous).apps.get_model("catalog", "Initiative")
        expected = dict(old_model._meta.get_field("topic").choices)
        assignments = {}
        for topic in (*expected, ""):
            row = old_model.objects.create(author_id=author.pk, title="Старая инициатива", description="Описание",
                                           topic=topic)
            assignments[row.pk] = topic or None

        MigrationExecutor(connection).migrate(latest)
        self.assertEqual(dict(Category.objects.values_list("slug", "name")), expected)
        self.assertEqual(dict(Initiative.objects.values_list("pk", "category__slug")), assignments)
