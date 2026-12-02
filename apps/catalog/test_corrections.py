from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.polls.models import Vote, VotingRound
from apps.polls.rounds import create_draft, transition
from apps.testing import CatalogCase

from .models import Initiative, InitiativeCorrection

Status = InitiativeCorrection.Status
State = VotingRound.State


class PublishedCorrectionTests(CatalogCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.idea = self.initiative(status=Initiative.Status.PUBLISHED, solution="Проверить существующие фонари.")
        self.history = self.url("corrections", self.idea.pk)
        self.detail = self.url("detail", self.idea.pk)
        self.proposal = {
            "title": "Освещение дворовой дорожки",
            "description": "На дорожке от ворот до подъезда темно.",
            "solution": "Установить два фонаря.",
            "reason": "Уточняю участок работ.",
        }
        self.client.force_login(self.author)

    def submit(self):
        self.assertRedirects(self.client.post(self.history, self.proposal), self.history)
        correction = self.idea.corrections.first()
        return correction, reverse("catalog:correction_review", args=[self.idea.pk, correction.pk])

    def test_only_author_can_request_and_only_author_or_moderator_can_see_history(self):
        edit = self.url("edit", self.idea.pk)
        original_title = self.idea.title
        self.assertEqual(self.client.get(edit).status_code, 403)
        self.assertEqual(self.client.post(edit, self.data(**self.proposal)).status_code, 403)
        self.assertContains(self.client.get(self.detail), self.history)
        draft = self.initiative()
        self.assertEqual(self.client.post(self.url("corrections", draft.pk), self.proposal).status_code, 404)
        correction, review = self.submit()
        self.assertEqual(self.client.post(review, {"action": "approve"}).status_code, 403)
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(self.detail), self.history)
        self.assertEqual(self.client.get(self.history).status_code, 404)
        self.assertEqual(self.client.post(self.history, self.proposal).status_code, 404)
        self.assertEqual(self.client.get(review).status_code, 404)
        self.assertEqual(self.client.post(review, {"action": "approve"}).status_code, 404)
        self.assertEqual(Client().get(review).status_code, 302)
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.post(self.history, self.proposal).status_code, 403)
        self.idea.refresh_from_db()
        self.assertEqual(self.idea.title, original_title)
        self.assertEqual(correction.author, self.author)

    def test_moderator_can_approve_once_and_history_keeps_original_text(self):
        original = (self.idea.title, self.idea.description, self.idea.solution)
        correction, review = self.submit()
        self.assertNotContains(Client().get(self.detail), self.proposal["description"])
        self.client.force_login(self.moderator)
        self.assertContains(self.client.get(self.url("queue")), review)
        page = self.client.get(review)
        self.assertContains(page, original[1])
        self.assertContains(page, self.proposal["description"])
        self.assertRedirects(self.client.post(review, {"action": "approve", "reason": "Уточнение проверено."}), review)
        correction.refresh_from_db()
        self.idea.refresh_from_db()
        self.assertEqual(correction.status, Status.APPROVED)
        self.assertEqual(correction.reviewer, self.moderator)
        self.assertIsNotNone(correction.reviewed_at)
        self.assertEqual(correction.review_reason, "Уточнение проверено.")
        fields = ("title", "description", "solution")
        self.assertEqual(correction.before, dict(zip(fields, original, strict=True)))
        self.assertEqual({field: getattr(self.idea, field) for field in fields}, correction.proposed)
        self.assertEqual(self.idea.status, Initiative.Status.PUBLISHED)
        self.assertFalse(self.idea.status_events.exists())
        self.assertNotContains(self.client.get(self.url("queue")), review)
        public = Client().get(self.detail)
        self.assertContains(public, self.proposal["description"])
        self.assertNotContains(public, original[1])
        self.assertNotContains(public, correction.reason)
        response = self.client.post(review, {"action": "reject", "reason": "Другое решение."}, follow=True)
        self.assertContains(response, "Исправление уже рассмотрено.")
        correction.refresh_from_db()
        self.assertEqual(correction.status, Status.APPROVED)
        self.assertEqual(correction.review_reason, "Уточнение проверено.")
        self.client.force_login(self.author)
        self.assertContains(self.client.get(self.history), review)
        self.assertContains(self.client.get(review), original[1])
        self.proposal["solution"] = "Установить три фонаря."
        second, second_review = self.submit()
        self.assertEqual(second.before, correction.proposed)
        self.client.force_login(self.moderator)
        self.assertRedirects(self.client.post(second_review, {"action": "approve"}), second_review)
        correction.refresh_from_db()
        self.assertEqual(correction.before, dict(zip(fields, original, strict=True)))

    def test_pending_request_cannot_be_replaced_and_rejection_allows_a_new_request(self):
        same = self.client.post(self.history, {
            "title": self.idea.title, "description": self.idea.description, "solution": self.idea.solution,
            "reason": "Проверка формы.",
        })
        self.assertContains(same, "Измените название, описание или предлагаемое решение.")
        self.assertFalse(self.idea.corrections.exists())
        correction, review = self.submit()
        duplicate = self.client.post(self.history, {**self.proposal, "title": "Другая правка"})
        self.assertContains(duplicate, "У этой инициативы уже есть исправление на проверке.")
        self.assertEqual(self.idea.corrections.count(), 1)
        self.client.force_login(self.moderator)
        missing_reason = self.client.post(review, {"action": "reject"})
        self.assertContains(missing_reason, "Укажите причину отклонения.")
        correction.refresh_from_db()
        self.assertEqual(correction.status, Status.PENDING)
        self.assertRedirects(self.client.post(review, {"action": "reject", "reason": "Уточните расположение."}), review)
        self.client.force_login(self.author)
        self.assertContains(self.client.get(review), "Уточните расположение.")
        self.assertNotContains(self.client.get(self.detail), self.proposal["description"])
        second, _ = self.submit()
        self.assertNotEqual(second.pk, correction.pk)
        self.assertEqual(self.idea.corrections.count(), 2)

    def test_moderator_cannot_review_own_correction(self):
        own = self.initiative(status=Initiative.Status.PUBLISHED)
        Initiative.objects.filter(pk=own.pk).update(author=self.moderator)
        self.client.force_login(self.moderator)
        history = self.url("corrections", own.pk)
        self.assertRedirects(self.client.post(history, self.proposal), history)
        review = reverse("catalog:correction_review", args=[own.pk, own.corrections.get().pk])
        self.assertNotContains(self.client.get(self.url("queue")), review)
        self.assertNotContains(self.client.get(review), "Одобрить и опубликовать")
        self.assertEqual(self.client.post(review, {"action": "approve"}).status_code, 403)

    def test_scheduled_and_active_votes_keep_original_text_and_recorded_vote(self):
        now = timezone.now()
        original = self.idea.description
        with patch("django.utils.timezone.now", return_value=now):
            round_ = create_draft(
                organizer=self.organizer, initiative=self.idea, organizer_name="Тестовый организатор",
                question="Поддерживаете установку фонарей?", demo_review=True, purpose="Сбор мнений",
                results_use="Подготовить сводку", starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=2),
            )
            self.assertIsNone(transition(round_id=round_.pk, organizer=self.organizer, action="schedule"))
            correction, review = self.submit()
            self.client.force_login(self.moderator)
            scheduled = self.client.post(review, {"action": "approve"}, follow=True)
            self.assertContains(scheduled, "Исправление можно опубликовать после окончания")

        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=1, minutes=1)):
            self.other.gosuslugi_linked_at = timezone.now()
            self.other.save(update_fields=["gosuslugi_linked_at"])
            self.client.force_login(self.other)
            vote_url = reverse("polls:vote", args=[round_.pk])
            option = round_.options.first()
            self.assertEqual(self.client.post(vote_url, {"option": option.pk}).status_code, 302)
            vote = Vote.objects.get(round=round_)
            self.client.force_login(self.moderator)
            active = self.client.post(review, {"action": "approve"}, follow=True)
            self.assertContains(active, "Исправление можно опубликовать после окончания")
            correction.refresh_from_db()
            self.assertEqual(correction.status, Status.PENDING)
            self.assertContains(Client().get(reverse("polls:detail", args=[round_.pk])), original)
            self.assertContains(Client().get(self.detail), original)

        with patch("django.utils.timezone.now", return_value=round_.ends_at):
            self.assertRedirects(self.client.post(review, {"action": "approve"}), review)
            self.assertIsNone(transition(round_id=round_.pk, organizer=self.organizer, action="sync"))
            self.assertIsNone(transition(round_id=round_.pk, organizer=self.organizer, action="publish"))
        correction.refresh_from_db()
        vote.refresh_from_db()
        round_.refresh_from_db()
        self.assertEqual(correction.status, Status.APPROVED)
        self.assertEqual(vote.option, option)
        self.assertEqual(round_.state, State.RESULTS_PUBLISHED)
        self.assertEqual(round_.ballot.question, "Поддерживаете установку фонарей?")
        self.assertEqual(round_.published_counts, {str(option.pk): 1})
        self.assertContains(Client().get(self.detail), self.proposal["description"])
