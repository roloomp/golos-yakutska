from datetime import timedelta
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.catalog import services as catalog
from apps.catalog.models import Favorite, Initiative, Territory
from apps.polls import rounds as polls
from apps.polls.notifications import schedule_round_notifications

from .models import Notification, Role, User
from .notifications import notify_initiative_status

Kind = Notification.Kind


@override_settings(CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True)
class NotificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user("+79140005501")
        cls.moderator = User.objects.create_user("+79140005502", role=Role.MODERATOR)
        cls.organizer = User.objects.create_user("+79140005503", role=Role.ORGANIZER)
        cls.follower = User.objects.create_user("+79140005504")
        cls.other = User.objects.create_user("+79140005505")
        cls.idea = Initiative.objects.create(
            author=cls.author, title="Освещение двора", territory=Territory.objects.get(pk="gubinsky"),
            latitude=62, longitude=129,
        )

    def schedule_round(self):
        Initiative.objects.filter(pk=self.idea.pk).update(status=Initiative.Status.PUBLISHED)
        starts = timezone.now() + timedelta(hours=1)
        round_ = polls.create_draft(
            organizer=self.organizer, initiative=self.idea, question="Поддерживаете инициативу?",
            organizer_name="Тестовый организатор", demo_review=True, purpose="Сбор мнений",
            results_use="Подготовить сводку", starts_at=starts, ends_at=starts + timedelta(hours=1),
        )
        self.assertFalse(Notification.objects.exists())
        self.assertIsNone(polls.transition(round_id=round_.pk, organizer=self.organizer, action="schedule"))
        return round_

    def test_initiative_events_notify_only_the_author_once(self):
        self.assertIsNone(catalog.submit(self.idea.pk, self.author))
        self.assertIsNone(catalog.moderate(self.idea.pk, self.moderator, "return", "Нужны подробности"))
        self.assertIsNone(catalog.submit(self.idea.pk, self.author))
        self.assertIsNone(catalog.moderate(self.idea.pk, self.moderator, "publish", ""))
        self.assertIsNotNone(catalog.submit(self.idea.pk, self.author))
        event = self.idea.status_events.first()
        notify_initiative_status(event, self.author.pk)
        entries = Notification.objects.order_by("pk")
        self.assertEqual(list(entries.values_list("status_event__next_status", flat=True)), [
            Initiative.Status.IN_MODERATION, Initiative.Status.NEEDS_REVISION,
            Initiative.Status.IN_MODERATION, Initiative.Status.PUBLISHED,
        ])
        self.assertEqual(set(entries.values_list("recipient_id", flat=True)), {self.author.pk})
        self.client.force_login(self.author)
        response = self.client.get(reverse("accounts:notifications"))
        self.assertContains(response, reverse("catalog:detail", args=[self.idea.pk]))
        self.assertContains(response, "Непрочитанных уведомлений: 4")
        self.assertContains(response, "Нужна доработка")
        self.assertNotContains(response, "Нужны подробности")

    def test_round_notices_appear_at_boundaries_without_sync(self):
        Favorite.objects.create(account=self.follower, initiative=self.idea)
        Favorite.objects.create(account=self.author, initiative=self.idea)
        round_ = self.schedule_round()
        schedule_round_notifications(round_, self.idea)
        self.assertEqual(polls.transition(round_id=round_.pk, organizer=self.organizer, action="schedule"),
                         polls.INVALID_TRANSITION)
        entries = Notification.objects.filter(round=round_)
        self.assertEqual(set(entries.values_list("recipient_id", flat=True)),
                         {self.author.pk, self.organizer.pk, self.follower.pk})
        self.assertEqual(entries.count(), 6)
        self.client.force_login(self.follower)
        notice_list = reverse("accounts:notifications")
        before = self.client.get(notice_list)
        self.assertContains(before, "Непрочитанных уведомлений: 0")
        self.assertNotContains(before, "Голосование началось")
        future = entries.get(recipient=self.follower, kind=Kind.ROUND_STARTED)
        self.assertEqual(self.client.post(reverse("accounts:read_notification", args=[future.pk])).status_code, 404)

        with patch("apps.accounts.notifications.timezone.now", return_value=round_.starts_at):
            response = self.client.get(notice_list)
            self.assertContains(response, "Непрочитанных уведомлений: 1")
            self.assertContains(response, "Голосование началось")
            self.assertNotContains(response, "Голосование завершилось")
            self.assertContains(response, f'{reverse("catalog:detail", args=[self.idea.pk])}#round-{round_.pk}')
        with patch("apps.accounts.notifications.timezone.now", return_value=round_.ends_at):
            self.assertContains(self.client.get(notice_list), "Голосование завершилось")
        round_.refresh_from_db()
        self.assertEqual(round_.state, round_.State.SCHEDULED)

    def test_favorite_changes_affect_only_future_notices(self):
        Favorite.objects.create(account=self.follower, initiative=self.idea)
        Favorite.objects.create(account=self.author, initiative=self.idea)
        round_ = self.schedule_round()
        favorite = reverse("catalog:favorite", args=[self.idea.pk])
        with patch("apps.accounts.notifications.timezone.now", return_value=round_.starts_at):
            self.client.force_login(self.follower)
            self.assertEqual(self.client.post(favorite, {"action": "remove"}).status_code, 302)
            self.assertEqual(list(Notification.objects.filter(recipient=self.follower).values_list("kind", flat=True)),
                             [Kind.ROUND_STARTED])
            self.client.force_login(self.other)
            self.assertEqual(self.client.post(favorite, {"action": "add"}).status_code, 302)
            self.assertEqual(list(Notification.objects.filter(recipient=self.other).values_list("kind", flat=True)),
                             [Kind.ROUND_ENDED])
            self.client.force_login(self.author)
            self.assertEqual(self.client.post(favorite, {"action": "remove"}).status_code, 302)
            self.assertEqual(Notification.objects.filter(recipient=self.author).count(), 2)

    def test_read_requires_ownership_post_and_csrf_and_is_idempotent(self):
        catalog.submit(self.idea.pk, self.author)
        entry = Notification.objects.get()
        target = reverse("accounts:read_notification", args=[entry.pk])
        notice_list = reverse("accounts:notifications")
        self.assertEqual(self.client.get(notice_list).status_code, 302)
        self.assertEqual(self.client.post(target).status_code, 302)
        self.client.force_login(self.moderator)
        self.assertContains(self.client.get(notice_list), "Уведомлений пока нет")
        self.assertEqual(self.client.post(target).status_code, 404)
        self.client.force_login(self.author)
        self.assertEqual(self.client.get(target).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.author)
        self.assertEqual(csrf.post(target).status_code, 403)
        self.assertRedirects(self.client.post(target), notice_list)
        entry.refresh_from_db()
        first_date = entry.read_at
        self.assertIsNotNone(first_date)
        self.assertRedirects(self.client.post(target), notice_list)
        entry.refresh_from_db()
        self.assertEqual(entry.read_at, first_date)
        response = self.client.get(notice_list)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertContains(response, "Непрочитанных уведомлений: 0")
