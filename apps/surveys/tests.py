from datetime import timedelta
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.polls.models import Vote
from apps.polls.tests import account, fixtures

from .models import Survey, SurveyResponse


@override_settings(POLLS_WRITE_ENABLED=True)
class SurveyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer, cls.idea, _ = fixtures()
        cls.user = account(2, eligible=False)
        now = timezone.now()
        cls.survey = Survey.objects.create(
            organizer=cls.organizer, initiative=cls.idea, organizer_name="Команда демо",
            purpose="Как используется место", results_use="Сводка для обсуждения",
            starts_at=now - timedelta(minutes=5), ends_at=now + timedelta(minutes=5),
        )

    def test_answers_are_separate_and_summary_is_private(self):
        url = reverse("surveys:detail", args=[self.survey.pk])
        self.assertContains(self.client.get(reverse("catalog:detail", args=[self.idea.pk])), url)
        self.client.force_login(self.user)
        self.assertContains(self.client.post(url, {"answer": "weekly"}, follow=True),
                            "Ответ сохранён. Он не считается голосом")
        self.client.post(url, {"answer": "daily"})
        self.assertEqual(SurveyResponse.objects.get().answer, "weekly")
        self.assertFalse(Vote.objects.exists())
        with patch("apps.surveys.views.timezone.now", return_value=self.survey.ends_at):
            self.assertNotContains(self.client.get(url), "Сводка для организатора")
            self.client.force_login(self.organizer)
            response = self.client.get(url)
            self.assertIn(("Несколько раз в неделю", 1), response.context["summary"])
            self.assertNotContains(response, self.user.phone)

    def test_window_visibility_csrf_and_read_only(self):
        url = reverse("surveys:detail", args=[self.survey.pk])
        self.client.force_login(self.user)
        with override_settings(POLLS_WRITE_ENABLED=False):
            self.assertEqual(self.client.post(url, {"answer": "daily"}).status_code, 403)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(url, {"answer": "daily"}).status_code, 403)
        for now in (self.survey.starts_at - timedelta(seconds=1), self.survey.ends_at):
            with patch("apps.surveys.views.timezone.now", return_value=now):
                self.client.post(url, {"answer": "daily"})
                self.assertNotContains(self.client.get(url), "Отправить ответ")
        self.idea.status = "DRAFT"
        self.idea.save(update_fields=["status"])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertFalse(SurveyResponse.objects.exists())

    def test_only_organizer_creates_survey(self):
        url = reverse("surveys:create", args=[self.idea.pk])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.organizer)
        response = self.client.post(url, {
            "organizer_name": "Демо", "purpose": "Изучить спрос", "results_use": "Обсудить с жителями",
            "starts_at": self.survey.starts_at.isoformat(), "ends_at": self.survey.ends_at.isoformat(),
        })
        self.assertRedirects(response, reverse("surveys:detail", args=[Survey.objects.latest("pk").pk]))
        self.assertEqual(Survey.objects.count(), 2)

    def test_invalid_or_multiple_answers_show_field_error(self):
        self.client.force_login(self.user)
        url = reverse("surveys:detail", args=[self.survey.pk])
        for answer, message in (
            ("outside_choices", "Выберите ответ из списка."),
            (["daily", "weekly"], "Выберите один ответ."),
        ):
            with self.subTest(answer=answer):
                response = self.client.post(url, {"answer": answer})
                self.assertContains(response, message, status_code=400)
        self.assertFalse(SurveyResponse.objects.exists())
