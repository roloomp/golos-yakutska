from datetime import timedelta
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Initiative
from apps.catalog.statistics import local_statistics
from apps.testing import CatalogCase

from .models import Ballot, ContestCycle, ContestWinner, Vote, VotingRound


class InitiativeDirectionsTests(CatalogCase):
    def setUp(self):
        now = timezone.now()
        for account in (self.author, self.other):
            account.gosuslugi_linked_at = now
            account.save(update_fields=["gosuslugi_linked_at"])

    def post_vote(self, account, round_, option):
        self.client.force_login(account)
        return self.client.post(
            reverse("polls:vote", args=[round_.pk]), {"option": option},
            headers={"Accept": "application/json"},
        )

    def test_author_selects_type_and_moderator_can_change_it(self):
        self.client.force_login(self.author)
        missing = self.client.post(self.url("create"), self.data(kind=""))
        self.assertTrue(missing.context["form"].has_error("kind", "required"))
        self.client.post(self.url("create"), self.data(kind="contest"))
        idea = Initiative.objects.get()
        self.assertEqual(idea.kind, Initiative.Kind.CONTEST)
        self.client.post(self.url("submit", idea.pk))
        self.client.force_login(self.moderator)
        page = self.client.get(self.url("detail", idea.pk))
        submission = page.context["moderation_form"]["submission_id"].value()
        response = self.client.post(self.url("moderate", idea.pk), {
            "submission_id": submission, "action": "publish", "kind": "local",
        })
        self.assertEqual(response.status_code, 302)
        idea.refresh_from_db()
        self.assertEqual(idea.kind, Initiative.Kind.LOCAL)
        self.assertTrue(VotingRound.objects.filter(ballot__initiative=idea, ballot__kind=Ballot.Kind.LOCAL).exists())

    def test_local_support_merging_preserves_reports_and_counts_unique_accounts(self):
        main = self.initiative(status=Initiative.Status.PUBLISHED, category=self.yards, title="Лёд на лестнице")
        duplicate = self.initiative(
            status=Initiative.Status.PUBLISHED, category=self.yards, title="Обледенела лестница",
        )
        self.client.force_login(self.author)
        self.assertEqual(self.client.post(self.url("classify", main.pk), {"kind": "local"}).status_code, 403)
        self.client.force_login(self.moderator)
        for idea in (main, duplicate):
            self.assertEqual(self.client.post(self.url("classify", idea.pk), {"kind": "local"}).status_code, 302)
        main_round, duplicate_round = list(VotingRound.objects.order_by("pk"))
        for round_ in (main_round, duplicate_round):
            option = round_.options.get().pk
            self.assertEqual(self.post_vote(self.author, round_, option).status_code, 200)
        self.assertContains(self.client.get(self.url("detail", main.pk)), "Вы поддержали эту инициативу")
        self.client.force_login(self.other)
        self.assertContains(self.client.get(self.url("detail", main.pk)), 'name="option"', count=1)
        self.client.force_login(self.moderator)
        response = self.client.post(self.url("merge", duplicate.pk), {"target": main.pk})
        self.assertRedirects(response, self.url("detail", main.pk))
        self.assertEqual(Vote.objects.count(), 2)
        duplicate.refresh_from_db()
        self.assertEqual((duplicate.merged_into_id, duplicate.author_id), (main.pk, self.author.pk))
        self.assertEqual(local_statistics()["issues"][0]["votes"], 1)
        self.assertEqual(local_statistics()["issues"][0]["reports"], 2)
        self.assertEqual(self.post_vote(self.other, duplicate_round, duplicate_round.options.get().pk).status_code, 404)
        self.assertEqual(self.post_vote(self.other, main_round, main_round.options.get().pk).status_code, 200)
        self.assertEqual(local_statistics()["issues"][0]["votes"], 2)

    def test_contest_runs_through_admission_two_rounds_and_frozen_winner(self):
        now = timezone.now()
        projects = [
            self.initiative(status=Initiative.Status.PUBLISHED, kind="contest", title=f"Проект {index}")
            for index in range(3)
        ]
        local = self.initiative(status=Initiative.Status.PUBLISHED, kind="local")
        self.client.force_login(self.organizer)
        response = self.client.post(reverse("polls:contest_create"), {
            "name": "Конкурс дворов", "purpose": "Выбрать проект", "finalist_limit": 2, "tie_break": "earlier",
            "starts_at": (now + timedelta(hours=1)).isoformat(), "cutoff": (now + timedelta(hours=2)).isoformat(),
            "final_starts_at": (now + timedelta(hours=2)).isoformat(),
            "ends_at": (now + timedelta(hours=3)).isoformat(),
        })
        cycle = ContestCycle.objects.get()
        cycle_url = reverse("polls:contest", args=[cycle.pk])
        self.assertRedirects(response, cycle_url)
        self.client.force_login(self.author)
        local_application = self.client.post(reverse("polls:contest_apply", args=[cycle.pk, local.pk]))
        self.assertEqual(local_application.status_code, 404)
        for project in projects:
            response = self.client.post(reverse("polls:contest_apply", args=[cycle.pk, project.pk]))
            self.assertRedirects(response, cycle_url, fetch_redirect_response=False)
        self.client.force_login(self.organizer)
        for entry in cycle.entries.all():
            self.client.post(reverse("polls:contest_admit", args=[cycle.pk, entry.pk]), {"action": "admit"})
        first = cycle.qualifying_round
        options = [first.options.get(candidate__initiative=project).pk for project in projects]
        self.assertContains(self.client.get(reverse("polls:detail", args=[first.pk])), "Вернуться к конкурсу")
        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=1, minutes=5)):
            self.assertEqual(self.post_vote(self.author, first, options[1]).status_code, 200)
            self.assertEqual(self.post_vote(self.author, first, options[2]).json()["code"], "ALREADY_VOTED")
            self.assertEqual(self.post_vote(self.other, first, options[2]).status_code, 200)
        final = cycle.final_round
        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=2, minutes=5)):
            self.assertContains(self.client.get(cycle_url), "Завершила участие")
            self.assertEqual(
                set(final.options.values_list("candidate__initiative_id", flat=True)), {projects[1].pk, projects[2].pk},
            )
            option = final.options.get(candidate__initiative=projects[2])
            self.assertEqual(self.post_vote(self.author, final, options[1]).json()["code"], "INVALID_OPTION")
            self.assertEqual(self.post_vote(self.author, final, option.pk).status_code, 200)
        projects[2].title = "Новый заголовок после подачи"
        projects[2].save(update_fields=["title"])
        with patch("django.utils.timezone.now", return_value=now + timedelta(hours=3, minutes=5)):
            winners_url = reverse("polls:winners")
            self.client.logout()
            response = self.client.get(winners_url)
            self.assertContains(response, "Проект 2")
            self.assertNotContains(response, projects[2].title)
            self.assertEqual(ContestWinner.objects.get().votes, 1)
            self.client.get(winners_url)
            winner = ContestWinner.objects.get()
            status_url = reverse("polls:winner_status", args=[winner.pk])
            self.client.force_login(self.author)
            self.assertEqual(self.client.post(status_url, {"status": "complete"}).status_code, 403)
            self.client.force_login(self.moderator)
            self.assertRedirects(self.client.post(status_url, {"status": "progress"}), winners_url)
            winner.refresh_from_db()
            self.assertEqual(winner.status, "progress")
            self.assertEqual(winner.votes, 1)
