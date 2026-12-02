from datetime import timedelta

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.decisions.models import Review
from apps.polls.models import Ballot, Vote, VotingOption, VotingRound

from .models import Initiative, Territory

Status = Initiative.Status
State = VotingRound.State


class StatisticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser("+79141114001")
        cls.analyst = User.objects.create_user("+79141114002")
        cls.resident = User.objects.create_user("+79141114003")
        cls.organizer = User.objects.create_user("+79141114004", role=Role.ORGANIZER)
        cls.moderator = User.objects.create_user("+79141114005", role=Role.MODERATOR)
        cls.staff = User.objects.create_user("+79141114006", is_staff=True)
        cls.inactive = User.objects.create_user("+79141114007", is_active=False)
        permission = Permission.objects.get(content_type__app_label="catalog", codename="view_statistics")
        cls.analyst.user_permissions.add(permission)
        cls.inactive.user_permissions.add(permission)

    def setUp(self):
        self.url = reverse("catalog:statistics")
        self.now = timezone.now()

    def make_round(self, initiative, state, *, starts=-2, ends=2, published_counts=None, question="Выбор для тура"):
        ballot = Ballot.objects.create(initiative=initiative, organizer=self.organizer, question=question)
        review, _ = Review.objects.get_or_create(initiative=initiative, reviewer=self.organizer)
        return VotingRound.objects.create(
            ballot=ballot, review=review, state=state, starts_at=self.now + timedelta(hours=starts),
            ends_at=self.now + timedelta(hours=ends), published_counts=published_counts,
        )

    def record_votes(self, round_, *accounts):
        option = VotingOption.objects.create(round=round_, choice=VotingOption.Choice.SUPPORT)
        Vote.objects.bulk_create(Vote(round=round_, account=account, option=option) for account in accounts)

    def test_statistics_requires_specific_permission(self):
        login = reverse("accounts:login")
        profile = reverse("accounts:profile")
        self.assertRedirects(self.client.get(self.url), f"{login}?next={self.url}")
        for account in (self.resident, self.organizer, self.moderator, self.staff):
            with self.subTest(role=account.role, staff=account.is_staff):
                self.client.force_login(account)
                self.assertEqual(self.client.get(self.url).status_code, 403)
                self.assertNotContains(self.client.get(profile), self.url)
        self.client.force_login(self.inactive)
        self.assertRedirects(self.client.get(self.url), f"{login}?next={self.url}")
        for account in (self.admin, self.analyst):
            self.client.force_login(account)
            self.assertContains(self.client.get(profile), self.url)
            response = self.client.get(self.url)
            self.assertContains(response, "<h1>Статистика</h1>", html=True)
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertEqual(self.client.post(self.url).status_code, 405)

    def test_counts_live_records_and_groups_votes_by_initiative_territory(self):
        local = Territory.objects.get(pk="avtodorozhny")
        other = Territory.objects.get(pk="gagarinsky")
        self.resident.territory = other
        self.resident.save(update_fields=["territory"])

        published = Initiative.objects.create(
            author=self.resident, title="Пешеходная дорожка", status=Status.PUBLISHED, territory=local,
        )
        Initiative.objects.create(author=self.resident, status=Status.IN_MODERATION, territory=local)
        draft = Initiative.objects.create(
            author=self.resident, title="Личный черновик", status=Status.DRAFT, territory=other,
        )
        citywide = Initiative.objects.create(
            author=self.organizer, status=Status.PUBLISHED, territory=other, citywide=True,
        )
        no_territory = Initiative.objects.create(author=self.organizer, status=Status.PUBLISHED)
        Initiative.objects.create(author=self.organizer, status=Status.NEEDS_REVISION)

        started = self.make_round(published, State.SCHEDULED)
        results = self.make_round(published, State.RESULTS_PUBLISHED, ends=-1, published_counts={"999": 95})
        self.make_round(published, State.OPEN, ends=-1)
        citywide_open = self.make_round(citywide, State.OPEN)
        self.make_round(citywide, State.SCHEDULED, starts=1)
        closed = self.make_round(no_territory, State.CLOSED, ends=-1)
        hidden = self.make_round(draft, State.OPEN, question="Внутренняя формулировка тура")
        self.make_round(published, State.DRAFT)
        self.record_votes(started, self.resident, self.analyst)
        self.record_votes(results, self.resident)
        self.record_votes(citywide_open, self.analyst)
        self.record_votes(closed, self.organizer)
        self.record_votes(hidden, self.moderator)

        self.client.force_login(self.analyst)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["initiative_total"], 6)
        self.assertEqual({row["label"]: row["count"] for row in response.context["statuses"]}, {
            Status.DRAFT.label: 1, Status.IN_MODERATION.label: 1,
            Status.NEEDS_REVISION.label: 1, Status.PUBLISHED.label: 3,
        })
        self.assertEqual(response.context["participation"], {
            "rounds": 6, "active_rounds": 2, "votes": 5, "accounts": 3,
        })
        self.assertEqual(
            {row["name"]: (row["initiatives"], row["votes"]) for row in response.context["territories"]},
            {local.name: (2, 3), other.name: (1, 0), "Общегородские": (1, 1), "Без территории": (2, 1)},
        )
        self.assertContains(response, 'max="3" value="3"')
        for private in (self.resident.phone, draft.title, hidden.ballot.question, VotingOption.Choice.SUPPORT.label):
            self.assertNotContains(response, private)

    def test_empty_database_shows_zero_counts_and_valid_charts(self):
        self.client.force_login(self.analyst)
        response = self.client.get(self.url)
        self.assertEqual(response.context["initiative_total"], 0)
        self.assertEqual([row["count"] for row in response.context["statuses"]], [0, 0, 0, 0])
        self.assertEqual(response.context["participation"], {
            "rounds": 0, "active_rounds": 0, "votes": 0, "accounts": 0,
        })
        self.assertEqual(response.context["territories"], [])
        self.assertContains(response, "Инициатив пока нет.")
        self.assertContains(response, "Голосов пока нет.")
        self.assertContains(response, "Активности по территориям пока нет.")
        self.assertContains(response, '<meter min="0" max="1" value="0"')
