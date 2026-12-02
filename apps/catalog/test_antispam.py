from unittest.mock import patch

from django.core.cache import cache

from apps.testing import CatalogCase
from config.limits import WINDOW

from .models import Initiative

Status = Initiative.Status


class InitiativeAntispamTests(CatalogCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        clock = patch("config.limits.time")
        self.clock = clock.start()
        self.clock.time.return_value = WINDOW
        self.addCleanup(clock.stop)
        self.client.force_login(self.author)

    def test_edit_limit_follows_account_between_peers_and_initiatives(self):
        first = self.initiative()
        second = self.initiative()
        edit = self.url("edit", second.pk)
        with patch.dict("config.limits.RULES", {"catalog:edit": (10, 1)}):
            self.assertEqual(self.client.get(edit).status_code, 200)
            self.assertEqual(self.client.post(self.url("edit", first.pk), self.data()).status_code, 302)
            blocked = self.client.post(edit, self.data(title="Новый заголовок"), REMOTE_ADDR="192.0.2.1")
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.headers["Retry-After"], str(WINDOW))
            second.refresh_from_db()
            self.assertEqual(second.title, "Освещение двора")
            self.assertEqual(self.client.get(edit).status_code, 200)
            self.clock.time.return_value += WINDOW
            self.assertEqual(self.client.post(edit, self.data(title="Новый заголовок")).status_code, 302)
            second.refresh_from_db()
            self.assertEqual(second.title, "Новый заголовок")

    def test_submission_limit_shared_by_create_edit_and_detail(self):
        returned = self.initiative(status=Status.NEEDS_REVISION)
        draft = self.initiative()
        data = self.data(action="submit", address="Двор", solution="Поставить фонари.", category=self.yards.pk)
        with patch.dict("config.limits.RULES", {"catalog:submit": (10, 2)}):
            self.assertEqual(self.client.post(self.url("create"), data).status_code, 302)
            self.assertEqual(self.client.post(self.url("edit", draft.pk), data).status_code, 302)
            blocked = self.client.post(self.url("submit", returned.pk), HTTP_ACCEPT="application/json")
            self.assertEqual(blocked.status_code, 429)
            self.assertEqual(blocked.json()["code"], "RATE_LIMITED")
            self.assertEqual(blocked.headers["Retry-After"], str(WINDOW))
            blocked_edit = self.client.post(self.url("edit", returned.pk), {**data, "title": "Изменение"})
            self.assertEqual(blocked_edit.status_code, 429)
        returned.refresh_from_db()
        self.assertEqual(returned.status, Status.NEEDS_REVISION)
        self.assertEqual(returned.title, "Освещение двора")
        self.assertFalse(returned.status_events.exists())

    def test_resubmission_peer_limit_spans_accounts(self):
        first = self.initiative(status=Status.NEEDS_REVISION)
        second = self.initiative(status=Status.NEEDS_REVISION)
        Initiative.objects.filter(pk=second.pk).update(author=self.other)
        with patch.dict("config.limits.RULES", {"catalog:submit": (1, 10)}):
            self.assertEqual(self.client.post(self.url("submit", first.pk)).status_code, 302)
            self.client.force_login(self.other)
            blocked = self.client.post(self.url("submit", second.pk), HTTP_X_FORWARDED_FOR="192.0.2.1")
            self.assertEqual(blocked.status_code, 429)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, Status.IN_MODERATION)
        self.assertEqual(second.status, Status.NEEDS_REVISION)

    def test_warning_shows_only_similar_published_initiatives(self):
        description = "Нужны новые фонари у подъездов двора."
        public = self.initiative(status=Status.PUBLISHED, title="Дворовое освещение", description=description)
        paraphrase = self.initiative(status=Status.PUBLISHED, title="Фонари у дома", description=description)
        self.initiative(status=Status.PUBLISHED, title="Площадка для собак", description="Нужна новая площадка.")
        private = self.initiative(status=Status.IN_MODERATION, title="Скрытая заявка", description=description)
        Initiative.objects.filter(pk=private.pk).update(author=self.other)
        draft = self.initiative(title="ОСВЕЩЕНИЕ дворовое!", description="У подъездов двора нужны новые фонари")
        url = self.url("submit", draft.pk)

        warning = self.client.post(url, {"confirmation": "invalid"}, follow=True)
        self.assertContains(warning, "Похожие инициативы")
        self.assertContains(warning, self.url("detail", public.pk))
        self.assertNotContains(warning, "Площадка для собак")
        self.assertNotContains(warning, private.title)
        self.assertIn("no-store", warning.headers["Cache-Control"])
        self.assertEqual([match.pk for match in warning.context["warning"].matches], [public.pk, paraphrase.pk])
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.DRAFT)
        self.assertFalse(draft.status_events.exists())
        confirmation = warning.context["warning"].confirmation
        self.assertRedirects(self.client.post(url, {"confirmation": confirmation}), self.url("detail", draft.pk))
        draft.refresh_from_db()
        self.assertEqual(draft.status, Status.IN_MODERATION)
        self.assertEqual(draft.status_events.count(), 1)

    def test_preview_is_available_only_to_author(self):
        self.initiative(status=Status.PUBLISHED)
        draft = self.initiative()
        preview = self.url("submission_preview", draft.pk)
        self.assertContains(self.client.get(preview), "Похожие инициативы")
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(preview).status_code, 404)

    def test_edit_and_resubmit_warns_and_requires_current_confirmation(self):
        public = self.initiative(status=Status.PUBLISHED)
        returned = self.initiative(status=Status.NEEDS_REVISION, title="Другое предложение")
        edit_url = self.url("edit", returned.pk)
        submit_url = self.url("submit", returned.pk)
        data = self.data(address="Двор", solution="Поставить фонари.", category=self.yards.pk)
        warning = self.client.post(edit_url, {**data, "action": "submit"}, follow=True)
        self.assertContains(warning, self.url("detail", public.pk))
        returned.refresh_from_db()
        self.assertEqual(returned.title, data["title"])
        self.assertEqual(returned.status, Status.NEEDS_REVISION)
        self.assertFalse(returned.status_events.exists())

        self.assertEqual(self.client.post(edit_url, {**data, "title": "Освещение двора!"}).status_code, 302)
        new_warning = self.client.post(
            submit_url, {"confirmation": warning.context["warning"].confirmation}, follow=True,
        )
        self.assertContains(new_warning, "Похожие инициативы")
        returned.refresh_from_db()
        self.assertEqual(returned.status, Status.NEEDS_REVISION)
        confirmation = new_warning.context["warning"].confirmation
        self.assertEqual(self.client.post(submit_url, {"confirmation": confirmation}).status_code, 302)
        returned.refresh_from_db()
        self.assertEqual(returned.status, Status.IN_MODERATION)
        self.assertEqual(returned.status_events.count(), 1)
