from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Favorite, Initiative, Territory
from apps.polls import rounds as polls

from .models import Notification, Role, User

Kind = Notification.Kind


@override_settings(CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True)
class NotificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user("+79140005501")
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
