from datetime import timedelta
from unittest.mock import patch

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.testing import CatalogCase, CheckpointCase

from . import services
from .models import Category, Initiative, StatusEvent

Status = Initiative.Status


class CatalogModerationTests(CatalogCase):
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

    def test_moderator_cannot_publish_draft_directly(self):
        draft = self.initiative()
        self.client.force_login(self.moderator)
        self.assertNotContains(self.client.get(self.url("queue")), draft.title)
        self.client.post(self.url("moderate", draft.pk), {"action": "publish"})
        self.assertFalse(draft.status_events.exists())
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.DRAFT)


class CheckpointModerationTests(CheckpointCase):
    def test_moderator_needs_another_reviewer_for_own_idea(self):
        self.user.role = "MODERATOR"
        self.user.save(update_fields=["role"])
        self.idea.author = self.user
        self.idea.status = Initiative.Status.IN_MODERATION
        self.idea.save()
        url = reverse("catalog:moderate", args=[self.idea.pk])
        self.assertEqual(self.client.post(url, {"action": "publish"}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("catalog:queue")), self.idea.title)
        self.assertEqual(Client().get(reverse("catalog:detail", args=[self.idea.pk])).status_code, 404)
