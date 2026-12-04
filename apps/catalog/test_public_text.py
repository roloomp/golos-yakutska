import json
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from apps.ai.moderation import inspect_text, rule_violation
from apps.ai.ollama import OllamaConnectionError
from apps.testing import CityCase

from .models import Comment, Initiative


class PublicTextRulesTests(SimpleTestCase):
    def test_categories_and_mixed_alphabets(self):
        for text, expected in (
            ("б.л.я.д.ь", "profanity"), ("ты идиoт", "insult"), ("я убью тебя", "threat"),
            ("выгнать всех якутов", "discrimination"), ("заработок без вложений", "spam"),
            ("его телефон +7 (999) 000-00-00", "privacy"),
            ("Служба плохо убирает снег, прохожие падают около дома 8.", None),
            ("Нужен свет у страховой и ремонт покрытия на улице Бляхера.", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(rule_violation(text), expected)

    @override_settings(MODERATION_OLLAMA=True, PUBLIC_DEMO=False)
    @patch("apps.ai.moderation.OllamaClient.generate")
    def test_model_only_returns_known_categories_and_grounded_findings(self, generate):
        fields = {"title": "Проверьте работы", "description": "Служба игнорирует обращения."}
        finding = {"field": "description", "category": "insult", "quote": "игнорирует", "severity": "review"}
        generate.return_value = json.dumps([finding])
        report, errors = inspect_text(fields)
        self.assertFalse(errors)
        self.assertEqual(report["warnings"], [{"field": "description", "category": "insult"}])
        self.assertNotIn("игнорирует", str(report))
        generate.return_value = json.dumps([{**finding, "severity": "block", "quote": "выдуманная цитата"}])
        self.assertEqual(inspect_text(fields), ({"source": "fallback", "warnings": []}, {}))
        generate.return_value = json.dumps([{**finding, "severity": "block"}])
        self.assertEqual(inspect_text(fields)[1], {"description": "insult"})
        generate.side_effect = OllamaConnectionError()
        self.assertEqual(inspect_text(fields)[0]["source"], "fallback")
        generate.reset_mock()
        self.assertEqual(inspect_text({"title": "ты идиот"})[1], {"title": "insult"})
        generate.assert_not_called()


class PublicTextWorkflowTests(CityCase):
    def test_direct_post_returns_original_text_and_no_row(self):
        data = {**self.fields, "description": "ты идиот"}
        response = self.client.post(reverse("catalog:create"), data)
        self.assertContains(response, 'aria-invalid="true"')
        self.assertEqual(response.context["form"]["description"].value(), data["description"])
        self.assertTrue(response.context["form"].has_error("description"))
        self.assertFalse(Initiative.objects.exists())

    def test_current_report_visible_to_moderator_only(self):
        self.client.post(reverse("catalog:create"), self.fields)
        idea = Initiative.objects.get()
        self.assertEqual(idea.status, Initiative.Status.IN_MODERATION)
        self.assertTrue(idea.text_report)
        detail = reverse("catalog:detail", args=[idea.pk])
        self.assertNotContains(self.client.get(detail), "Автоматическая проверка текста")
        self.client.force_login(self.moderator)
        self.assertContains(self.client.get(detail), "Выполнена базовая проверка.")
        self.assertContains(self.client.get(reverse("catalog:queue")), "Автоматическая проверка текста")

    def test_published_edits_comments_and_old_draft_submission(self):
        idea = Initiative.objects.create(author=self.author, title="Площадка", description="ты идиот",
                                        territory_id="gubinsky", latitude=62, longitude=129)
        self.client.post(reverse("catalog:submit", args=[idea.pk]))
        idea.refresh_from_db()
        self.assertEqual(idea.status, Initiative.Status.DRAFT)
        idea.status = Initiative.Status.PUBLISHED
        idea.description = "Обновить покрытие."
        idea.save()
        response = self.client.post(reverse("catalog:corrections", args=[idea.pk]), {
            "title": idea.title, "description": "я убью тебя", "reason": "Уточнить описание",
        })
        self.assertTrue(response.context["form"].has_error("description"))
        response = self.client.post(reverse("catalog:comment", args=[idea.pk]), {"text": "б.л.я.д.ь"})
        self.assertContains(response, "б.л.я.д.ь", status_code=400)
        comment = Comment.objects.create(initiative=idea, author=self.author, text="Здесь нужна скамейка.")
        response = self.client.post(reverse("catalog:edit_comment", args=[idea.pk, comment.pk]),
                                    {"text": "его почта owner@example.invalid"})
        self.assertEqual(response.status_code, 400)
        comment.refresh_from_db()
        self.assertEqual(comment.text, "Здесь нужна скамейка.")
