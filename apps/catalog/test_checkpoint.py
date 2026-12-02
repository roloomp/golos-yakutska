from unittest.mock import patch

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.polls import services
from apps.polls.models import Vote
from apps.polls.tests import account, create_round, fixtures

from .models import Category, Initiative


@override_settings(PUBLIC_DEMO=False, CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True)
class CheckpointTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer, cls.idea, cls.round = fixtures()
        cls.user = account(2)
        cls.idea.territory_id = "gubinsky"
        cls.idea.citywide = True
        cls.idea.save()
        cls.other = Initiative.objects.create(
            author=cls.organizer, title="Пешеходная дорожка", description="Описание",
            territory_id="gagarinsky", status=Initiative.Status.PUBLISHED,
        )
        other_round = create_round(cls.organizer, cls.other, timezone.now())
        other_round.ballot.question = "Добавить дорожку?"
        other_round.ballot.save()
        services.transition(round_id=other_round.pk, organizer=cls.organizer, action="schedule")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.user)

    def test_change_district_and_override_filter(self):
        profile = reverse("accounts:profile")
        for key in ("gagarinsky", "gubinsky"):
            self.assertRedirects(self.client.post(profile, {"territory": key}), profile)
            self.user.refresh_from_db()
            self.assertEqual(self.user.territory_id, key)
        self.client.post(profile, {"territory": "unknown", "role": "MODERATOR"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.territory_id, "gubinsky")
        self.assertEqual(self.user.role, "RESIDENT")
        for url, local, other in (
            ("catalog:index", self.idea.title, self.other.title),
            ("polls:index", self.round.ballot.question, "Добавить дорожку?"),
        ):
            page = self.client.get(reverse(url))
            self.assertContains(page, local)
            self.assertNotContains(page, other)
            self.assertContains(self.client.get(reverse(url), {"territory": ""}), other)
            city = self.client.get(reverse(url), {"territory": "citywide"})
            self.assertContains(city, local)
            self.assertNotContains(city, other)
        self.client.post(profile, {"territory": ""})
        self.assertContains(self.client.get(reverse("catalog:index")), self.other.title)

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

    def test_vote_confirmation_storage_then_published_totals(self):
        endpoint = reverse("polls:vote", args=[self.round.pk])
        detail = reverse("catalog:detail", args=[self.idea.pk])
        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            self.assertContains(self.client.get(detail), endpoint)
            form = {"option": self.round.options.first().pk, "return_to": "initiative"}
            page = self.client.post(endpoint, form, follow=True)
            self.assertContains(page, "Ваш голос учтён")
            self.assertEqual(self.client.post(endpoint, form).status_code, 409)
            self.assertEqual(Vote.objects.filter(round=self.round, account=self.user).count(), 1)
        self.client.force_login(self.organizer)
        endpoint = reverse("polls:transition", args=[self.round.pk])
        with patch("apps.polls.services.timezone.now", return_value=self.round.ends_at):
            self.client.post(endpoint, {"action": "sync"})
            self.client.post(endpoint, {"action": "publish"})
        self.assertContains(Client().get(detail), "Участников: 1")

    def test_limits_ignore_forwarded_identity_and_protect_accounts_across_peers(self):
        url = reverse("polls:status", args=[self.round.pk])
        with patch.dict("config.limits.RULES", {"polls:status": (10, 1)}):
            self.assertEqual(self.client.get(url).status_code, 200)
            with self.assertLogs("golos.security", level="WARNING") as logs:
                denied = self.client.get(url, REMOTE_ADDR="192.0.2.10")
            self.assertEqual(denied.status_code, 429)
            self.assertIn("Retry-After", denied)
            self.assertNotIn(self.user.phone, str(logs.output))
        register = reverse("accounts:register")
        anon = Client()
        with patch.dict("config.limits.RULES", {"accounts:register": (1, 0)}):
            anon.post(register, {})
            denied = anon.post(register, {}, HTTP_X_FORWARDED_FOR="192.0.2.10")
            self.assertEqual(denied.status_code, 429)
        self.assertEqual(anon.post(register, {"x": "a" * 65536}).status_code, 413)

    def test_ai_access_and_preservation(self):
        url = reverse("catalog:suggestion")
        fields = {"category": Category.objects.get(slug="light").pk,
                  "description": "Исходный текст", "title": "Двор"}
        before = Initiative.objects.count()
        with override_settings(AI_BACKEND="off"):
            self.assertEqual(self.client.post(url, fields).status_code, 403)
        with override_settings(AI_BACKEND="example"):
            response = self.client.post(url, fields)
            self.assertContains(response, "Демонстрационный пример — ИИ не вызывается")
            self.assertContains(response, fields["description"])
            self.assertEqual(response.context["form"]["category"].value(), str(fields["category"]))
        with override_settings(AI_BACKEND="local", AI_MODEL="test"), patch(
            "apps.catalog.assistant.HTTPConnection",
        ) as connection:
            transport = connection.return_value
            transport.request.side_effect = TimeoutError
            response = self.client.post(url, fields)
            self.assertContains(response, "Можно продолжить вручную")
            self.assertContains(response, fields["description"])
            self.assertNotIn(fields["description"], str(transport.request.call_args))
            self.assertNotIn(self.user.phone, str(transport.request.call_args))
            transport.request.side_effect = None
            transport.getresponse.return_value.status = 200
            transport.getresponse.return_value.read.return_value = b'{"done":true,"response":"<b>idea</b>"}'
            self.assertContains(self.client.post(url, fields), "&lt;b&gt;idea&lt;/b&gt;")
        self.assertEqual(Initiative.objects.count(), before)

    @override_settings(AI_BACKEND="example")
    def test_new_category_uses_generic_ai_example(self):
        category = Category.objects.create(slug="nature", name="Природа")
        response = self.client.post(
            reverse("catalog:suggestion"), {"category": category.pk}, HTTP_ACCEPT="application/json",
        )
        self.assertIn("Предлагаю улучшить городской объект.", response.json()["advice"])
