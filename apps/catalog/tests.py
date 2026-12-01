import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connections, transaction
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.polls import services as polls
from apps.polls.models import Vote

from . import services
from .models import Initiative, Territory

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

    def test_migrations_load_exact_territory_names(self):
        data = json.loads(Path(settings.BASE_DIR, "data/source/data_Yakutsk.json").read_text(encoding="utf-8"))
        self.assertEqual(
            dict(Territory.objects.values_list("key", "name")),
            {item["value"]: item["label"] for item in data["districts"]},
        )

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
        invalid = self.client.post(moderation_url, {"action": "return", "reason": "   "})
        self.assertContains(invalid, "Укажите причину возврата.", status_code=400)
        self.client.post(moderation_url, {"action": "return", "reason": "Уточните место."})
        self.assertEqual(self.client.get(detail_url).status_code, 404)

        self.client.force_login(self.author)
        self.assertContains(self.client.get(detail_url), "Уточните место.")
        response = self.client.post(self.url("edit", initiative.pk), self.data(title="Фонари во дворе"))
        self.assertRedirects(response, detail_url)
        self.client.post(submit_url)

        self.client.force_login(self.moderator)
        self.assertRedirects(self.client.post(moderation_url, {"action": "publish"}), detail_url)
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
            (Status.IN_MODERATION, Status.PUBLISHED, self.moderator.pk, ""),
        ])
        public = Client().get(detail_url)
        self.assertContains(public, "Фонари во дворе")
        self.assertNotContains(public, "Уточните место.")
        self.assertNotContains(public, "История статусов")
        self.assertNotContains(public, self.author.phone)
        self.assertNotContains(public, self.moderator.phone)
        self.client.force_login(self.author)
        self.assertEqual(self.client.post(self.url("edit", initiative.pk), self.data()).status_code, 403)
        self.assertEqual(self.client.post(submit_url).status_code, 302)
        self.assertEqual(initiative.status_events.count(), 4)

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
