from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, connection, connections, transaction
from django.db.models import JSONField, Value
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.catalog.models import Initiative
from apps.decisions.models import Review

from . import services
from .models import Vote, VotingRound

State = VotingRound.State


def account(number, *, eligible=True, role=Role.RESIDENT):
    return get_user_model().objects.create_user(
        phone=f"+79140000{number:03d}",
        role=role,
        gosuslugi_linked_at=timezone.now() if eligible else None,
    )


def create_round(organizer, initiative, moment):
    return services.create_draft(
        organizer=organizer,
        initiative=initiative,
        organizer_name="Команда демо",
        question="Поддерживаете инициативу?",
        purpose="Собрать мнения",
        results_use="Подготовить сводку",
        starts_at=moment + timedelta(minutes=5),
        ends_at=moment + timedelta(minutes=10),
        demo_review=True,
    )


def fixtures():
    organizer = account(1, role=Role.ORGANIZER)
    initiative = Initiative.objects.create(
        author=organizer, title="Освещение двора", description="Описание",
        status=Initiative.Status.PUBLISHED,
    )
    round_ = create_round(organizer, initiative, timezone.now())
    services.transition(round_id=round_.pk, organizer=organizer, action="schedule")
    return organizer, initiative, round_


@override_settings(POLLS_WRITE_ENABLED=True)
class PollViewsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer, cls.initiative, cls.round = fixtures()
        cls.draft = create_round(cls.organizer, cls.initiative, timezone.now())
        cls.voter = account(2)
        cls.other = account(3)
        cls.option, cls.second, _ = cls.round.options.all()

    def url(self, name, round_=None):
        return reverse(f"polls:{name}", args=[(round_ or self.round).pk])

    def post_vote(self, client, option=None, **extra):
        return client.post(
            self.url("vote"), {"option": (option or self.option).pk, **extra},
            HTTP_ACCEPT="application/json",
        )

    def test_vote_and_repeat_from_another_session(self):
        self.client.force_login(self.voter)
        second_device = Client()
        second_device.force_login(self.voter)
        self.assertNotEqual(self.client.session.session_key, second_device.session.session_key)
        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            response = self.post_vote(self.client, account_id=self.other.pk)
            self.assertEqual(response.json(), {"saved": True})
            self.assertEqual(second_device.get(self.url("status")).json(), {
                "hasVoted": True, "canVote": False,
            })
            repeat = self.post_vote(second_device, self.second)
            self.assertEqual(repeat.status_code, 409)
            self.assertEqual(repeat.json()["code"], "ALREADY_VOTED")
            page = second_device.get(self.url("detail"))
            self.assertContains(page, "Вы уже голосовали")
            self.assertNotContains(page, "Проголосовать")
            self.assertNotContains(page, self.voter.phone)
            self.client.force_login(self.other)
            status = self.client.get(self.url("status"))
            self.assertEqual(status.json(), {"hasVoted": False, "canVote": True})
            self.assertIn("no-store", status.headers["Cache-Control"])
        vote = Vote.objects.get()
        self.assertEqual((vote.account_id, vote.option_id), (self.voter.pk, self.option.pk))

    def test_rejects_anonymous_csrf_and_non_post(self):
        response = self.post_vote(self.client)
        self.assertRedirects(
            response, reverse("accounts:login") + "?next=" + self.url("detail"),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.get(self.url("vote")).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.voter)
        self.assertEqual(self.post_vote(csrf_client).status_code, 403)
        self.assertFalse(Vote.objects.exists())

    def test_invalid_option_and_not_eligible(self):
        self.client.force_login(account(4, eligible=False))
        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            self.assertEqual(self.post_vote(self.client).json()["code"], "NOT_ELIGIBLE")
            self.client.force_login(self.voter)
            foreign = self.draft.options.first()
            self.assertEqual(self.post_vote(self.client, foreign).json()["code"], "INVALID_OPTION")
            invalid = self.client.post(self.url("vote"), {}, HTTP_ACCEPT="application/json")
            self.assertEqual(invalid.status_code, 400)
        self.assertFalse(Vote.objects.exists())

    def test_non_javascript_submission_redirects_after_success(self):
        self.client.force_login(self.voter)
        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            response = self.client.post(self.url("vote"), {"option": self.option.pk})
        self.assertRedirects(response, self.url("detail"))
        self.assertTrue(Vote.objects.filter(account=self.voter, option=self.option).exists())

    def test_rejects_before_start_at_deadline_and_after(self):
        self.client.force_login(self.voter)
        for moment in (
            self.round.starts_at - timedelta(microseconds=1),
            self.round.ends_at,
            self.round.ends_at + timedelta(seconds=1),
        ):
            with self.subTest(moment=moment), patch(
                "apps.polls.services.timezone.now", return_value=moment
            ):
                self.assertEqual(self.post_vote(self.client).json()["code"], "VOTING_CLOSED")
        self.assertFalse(Vote.objects.exists())

    def test_public_visibility_and_read_only_mode(self):
        self.assertEqual(self.client.get(self.url("detail", self.draft)).status_code, 404)
        self.assertEqual(self.client.get(self.url("status", self.draft)).status_code, 404)
        self.client.force_login(self.voter)
        with override_settings(POLLS_WRITE_ENABLED=False), patch(
            "apps.polls.services.timezone.now", return_value=self.round.starts_at
        ):
            self.assertFalse(self.client.get(self.url("status")).json()["canVote"])
            self.assertEqual(self.post_vote(self.client).status_code, 403)
        self.initiative.status = Initiative.Status.IN_MODERATION
        self.initiative.save(update_fields=["status"])
        self.assertEqual(self.client.get(self.url("detail")).status_code, 404)
        self.assertEqual(self.post_vote(self.client).status_code, 404)
        self.assertFalse(Vote.objects.exists())

    def test_organizer_must_own_round_and_supply_review(self):
        self.client.force_login(account(5, role=Role.ORGANIZER))
        self.assertEqual(self.client.get(self.url("manage", self.draft)).status_code, 403)
        self.assertEqual(self.client.post(
            self.url("transition", self.draft), {"action": "schedule"}
        ).status_code, 403)
        self.client.force_login(self.organizer)
        data = {
            "initiative": self.initiative.pk, "organizer_name": "Команда демо", "question": "Вопрос",
            "purpose": "Цель", "results_use": "Для сводки",
            "starts_at": (timezone.localtime() + timedelta(hours=1)).isoformat(),
            "ends_at": (timezone.localtime() + timedelta(hours=2)).isoformat(),
        }
        url = reverse("polls:organize")
        self.assertEqual(self.client.post(url, data).status_code, 200)
        self.assertEqual(VotingRound.objects.count(), 2)
        response = self.client.post(url, {**data, "demo_review": "on"})
        new_round = VotingRound.objects.latest("pk")
        self.assertRedirects(response, self.url("manage", new_round))
        self.assertEqual(new_round.state, State.DRAFT)
        self.assertTrue(new_round.review.is_demo)
        self.assertEqual(new_round.review.initiative_id, self.initiative.pk)

    def test_edit_draft_then_freeze_rules_at_publication(self):
        self.client.force_login(self.organizer)
        manage_url = self.url("manage", self.draft)
        new_start = timezone.localtime().replace(second=0, microsecond=0) + timedelta(hours=2)
        new_end = new_start + timedelta(hours=1)
        data = {
            "organizer_name": "Команда демо", "question": "Уточнённый вопрос",
            "purpose": "Уточнённая цель", "results_use": "Для сводки",
            "starts_at": new_start.strftime("%Y-%m-%dT%H:%M"),
            "ends_at": new_end.strftime("%Y-%m-%dT%H:%M"),
        }
        self.assertRedirects(self.client.post(manage_url, data), manage_url)
        self.assertRedirects(self.client.post(
            self.url("transition", self.draft), {"action": "schedule"}
        ), manage_url)
        response = self.client.post(manage_url, {**data, "question": "Другой вопрос"})
        self.assertContains(response, "Правила этого тура уже нельзя изменить.", status_code=409)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.state, State.SCHEDULED)
        self.assertEqual(self.draft.ballot.question, data["question"])
        self.assertEqual(self.draft.starts_at, new_start)
        self.assertEqual(self.draft.ends_at, new_end)

    def test_draft_rejects_datetime_overflow_as_field_error(self):
        self.client.force_login(self.organizer)
        fields = {
            "organizer_name": "Команда демо", "question": "Вопрос", "purpose": "Цель", "results_use": "Для сводки",
            "starts_at": (timezone.now() + timedelta(hours=1)).isoformat(),
        }
        for value in ("9999-12-31T23:59:59-01:00", "9999-12-31T23:59:59+00:00"):
            with self.subTest(value=value):
                response = self.client.post(self.url("manage", self.draft), {**fields, "ends_at": value})
                self.assertContains(response, "Укажите дату и время в допустимом диапазоне.")
                self.assertTrue(response.context["form"].has_error("ends_at", "invalid"))
        original_end = self.draft.ends_at
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.ends_at, original_end)

    def test_vote_rejects_multiple_submitted_options(self):
        self.client.force_login(self.voter)
        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            response = self.client.post(
                self.url("vote"), {"option": [self.option.pk, self.second.pk]}, HTTP_ACCEPT="application/json",
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "INVALID_OPTION")
        self.assertFalse(Vote.objects.exists())

    def test_wrong_review_cannot_publish_rules(self):
        review = Review.objects.create(initiative=self.initiative, reviewer=self.voter)
        self.draft.review = review
        self.draft.save(update_fields=["review"])
        self.assertEqual(services.transition(
            round_id=self.draft.pk, organizer=self.organizer, action="schedule"
        ), "INVALID_TRANSITION")
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.state, State.DRAFT)

    def test_close_and_publish_are_separate_and_hide_individual_votes(self):
        self.client.force_login(self.organizer)
        transition_url = self.url("transition")
        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            self.client.post(transition_url, {"action": "sync"})
            self.round.refresh_from_db()
            self.assertEqual(self.round.state, State.OPEN)
            self.client.post(transition_url, {"action": "publish"})
            self.assertEqual(services.cast_vote(
                round_id=self.round.pk, account_id=self.voter.pk, option_id=self.option.pk
            ), None)
        with patch("apps.polls.services.timezone.now", return_value=self.round.ends_at):
            self.client.post(transition_url, {"action": "sync"})
            guest = Client()
            self.assertContains(guest.get(self.url("detail")), "Итоги ещё не опубликованы")
            organizer_page = self.client.get(self.url("manage"))
            self.assertContains(organizer_page, "Участников: 1")
            self.assertNotContains(organizer_page, self.voter.phone)
            self.client.post(transition_url, {"action": "publish", "ends_at": "2000-01-01"})
            self.round.refresh_from_db()
            self.assertEqual(self.round.state, State.RESULTS_PUBLISHED)
            self.assertEqual(self.round.published_counts, {str(self.option.pk): 1})
            result = guest.get(self.url("detail"))
            self.assertContains(result, "Участников: 1")
            self.assertContains(result, "Большинство среди голосов за и против")
            self.assertNotContains(result, self.voter.phone)

    def test_results_with_zero_votes_tie_and_abstentions(self):
        options = list(self.round.options.all())
        summary = services.summarize(self.round, {})
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["majority"], "")
        summary = services.summarize(self.round, {
            str(options[0].pk): 1, str(options[1].pk): 1, str(options[2].pk): 4,
        })
        self.assertEqual(summary["total"], 6)
        self.assertEqual(summary["majority"], "")
        self.assertEqual([str(row["percent"]) for row in summary["rows"]], ["16.7", "16.7", "66.7"])
        self.assertEqual(services.summarize(self.round, {str(options[2].pk): 5})["majority"], "")

    def test_public_results_fragment_updates_count_then_renders_published_breakdown(self):
        fragment_url = self.url("results")
        idea_url = reverse("catalog:detail", args=[self.initiative.pk])
        options = list(self.round.options.all())
        initial = self.client.get(idea_url)
        self.assertContains(initial, f'data-results-url="{fragment_url}"')
        self.assertContains(initial, f'datetime="{timezone.localtime(self.round.starts_at).isoformat()}"')
        self.assertContains(initial, f'datetime="{timezone.localtime(self.round.ends_at).isoformat()}"')
        self.assertContains(initial, "Участников: 0")

        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            for voter, option in zip((self.voter, self.other, account(6)), options, strict=True):
                self.assertIsNone(services.cast_vote(round_id=self.round.pk, account_id=voter.pk, option_id=option.pk))
            with self.assertNumQueries(1):
                live = self.client.get(fragment_url)
            self.assertContains(live, "Участников: 3")
            self.assertContains(live, "Идёт голосование")
            self.assertNotContains(live, "<meter")
            self.assertNotContains(live, "Большинство")
            self.assertIn("no-store", live.headers["Cache-Control"])

        with patch("apps.polls.services.timezone.now", return_value=self.round.ends_at):
            closed = self.client.get(fragment_url)
            self.assertContains(closed, "Голосование завершено")
            self.assertContains(closed, "Итоги ещё не опубликованы")
            self.assertNotContains(closed, "<meter")
            for action in ("sync", "publish"):
                self.assertIsNone(services.transition(round_id=self.round.pk, organizer=self.organizer, action=action))

        Vote.objects.filter(account=self.other, round=self.round).delete()
        for url in (fragment_url, idea_url):
            with self.subTest(url=url):
                result = self.client.get(url)
                self.assertContains(result, "Участников: 3")
                self.assertContains(result, 'max="3" value="1"', count=3)
                self.assertContains(result, "33,3%", count=3)
                self.assertContains(result, "Большинства среди голосов за и против нет.")
                self.assertNotContains(result, "data-results-url")

    def test_results_fragment_handles_empty_snapshot_and_checks_visibility(self):
        url = self.url("results")
        with patch("apps.polls.services.timezone.now", return_value=self.round.ends_at):
            for action in ("sync", "publish"):
                self.assertIsNone(services.transition(round_id=self.round.pk, organizer=self.organizer, action=action))
        with self.assertNumQueries(2):
            empty = self.client.get(url)
        self.assertContains(empty, "Голосов не было")
        self.assertContains(empty, 'max="1" value="0"', count=3)
        self.assertNotContains(empty, "data-results-url")
        self.assertEqual(self.client.post(url).status_code, 405)
        self.assertEqual(self.client.get(self.url("results", self.draft)).status_code, 404)

        Vote.objects.create(round=self.round, account=self.voter, option=self.option)
        for missing_snapshot in (None, Value(None, output_field=JSONField())):
            VotingRound.objects.filter(pk=self.round.pk).update(published_counts=missing_snapshot)
            with self.assertNumQueries(1):
                live = self.client.get(url)
            self.assertContains(live, "Итоги ещё не опубликованы")
            self.assertContains(live, "Участников: 1")
        Initiative.objects.filter(pk=self.initiative.pk).update(status=Initiative.Status.IN_MODERATION)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_seed_initiative_is_repeatable(self):
        output = StringIO()
        call_command("seed_poll_initiative", self.organizer.pk, stdout=output)
        call_command("seed_poll_initiative", self.organizer.pk, stdout=output)
        self.assertEqual(Initiative.objects.filter(title__startswith="Демо:").count(), 1)


@override_settings(POLLS_WRITE_ENABLED=True)
class PollConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.organizer, self.initiative, self.round = fixtures()
        self.voter = account(2)
        self.option, self.second, _ = self.round.options.all()

    def cast(self, option, *, voter=None):
        return services.cast_vote(
            round_id=self.round.pk,
            account_id=(voter or self.voter).pk,
            option_id=option.pk,
        )

    def test_database_rejects_duplicate_and_wrong_round(self):
        other_round = create_round(self.organizer, self.initiative, timezone.now())
        with self.assertRaises(IntegrityError) as foreign, transaction.atomic():
            Vote.objects.bulk_create([
                Vote(round=self.round, account=self.voter, option=other_round.options.first())
            ])
        self.assertEqual(foreign.exception.__cause__.diag.constraint_name, "polls_vote_option_round_fk")
        Vote.objects.create(round=self.round, account=self.voter, option=self.option)
        with self.assertRaises(IntegrityError) as duplicate, transaction.atomic():
            Vote.objects.bulk_create([
                Vote(round=self.round, account=self.voter, option=self.second)
            ])
        self.assertEqual(duplicate.exception.__cause__.diag.constraint_name, "polls_vote_round_account_uniq")

    def test_concurrent_attempts_commit_once(self):
        start = Barrier(2, timeout=5)

        def worker(option):
            try:
                start.wait()
                return self.cast(option)
            finally:
                connections.close_all()

        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(worker, (self.option, self.second), timeout=10))
            self.assertCountEqual(results, [None, "ALREADY_VOTED"])
            self.assertEqual(Vote.objects.get().option_id, (self.option, self.second)[results.index(None)].pk)
            self.assertIsNone(self.cast(self.option, voter=account(3)))
        self.assertEqual(Vote.objects.count(), 2)

    def test_deadline_passes_while_query_waits_for_round_lock(self):
        pid_queue = Queue()

        def worker():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pid_queue.put(cursor.fetchone()[0])
                return self.cast(self.option)
            finally:
                connections.close_all()

        with patch("apps.polls.services.timezone.now", return_value=self.round.starts_at) as clock:
            with ThreadPoolExecutor(max_workers=1) as pool:
                with transaction.atomic():
                    VotingRound.objects.select_for_update().get(pk=self.round.pk)
                    pending = pool.submit(worker)
                    pid = pid_queue.get(timeout=5)
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT pg_blocking_pids(%s)", [pid])
                            if cursor.fetchone()[0]:
                                break
                        sleep(0.01)
                    else:
                        self.fail("Попытка голосования не дошла до блокировки тура.")
                    clock.return_value = self.round.ends_at
                self.assertEqual(pending.result(timeout=5), "VOTING_CLOSED")
        self.assertFalse(Vote.objects.exists())
