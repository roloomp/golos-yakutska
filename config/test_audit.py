import json
import logging
from datetime import UTC, datetime, timedelta
from io import StringIO
from unittest.mock import patch

from django.core.cache import cache
from django.db import transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.catalog.models import Category, Comment, CommentReport, Initiative
from apps.polls import rounds as polls


@override_settings(PUBLIC_DEMO=False, CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True)
class AuditTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.stream = StringIO()
        handler = logging.getLogger("golos").handlers[0]
        self.enterContext(patch.object(handler, "stream", self.stream))

    def events(self):
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]

    def test_registration_logs_id_without_credentials(self):
        phone = "+79140006501"
        password = "Fictional#Tree17"
        fields = {"phone": phone, "password1": password, "display_name": "Закрытое имя", "personal_data_consent": "on"}
        with self.captureOnCommitCallbacks(execute=True):
            rejected = self.client.post(reverse("accounts:register"), {**fields, "password2": "other"})
            self.assertEqual(rejected.status_code, 200)
            registered = self.client.post(reverse("accounts:register"), {**fields, "password2": password})
            self.assertEqual(registered.status_code, 302)
        account = User.objects.get(phone=phone)
        event, = self.events()
        timestamp = datetime.fromisoformat(event.pop("timestamp"))
        self.assertEqual(timestamp.tzinfo, UTC)
        self.assertEqual(event, {
            "logger": "golos.audit", "level": "INFO", "action": "account.registered",
            "user_id": account.pk, "object_type": "account", "object_id": account.pk,
        })

    def test_export_logs_only_account_id(self):
        phone = "+79140006510"
        email = "resident@example.com"
        password = "Fictional#Tree17"
        account = User.objects.create_user(phone, password, email=email)
        self.client.force_login(account)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("accounts:data_export"), {"password": password}, secure=True)
        self.assertEqual(response.status_code, 200)
        event, = self.events()
        self.assertEqual(event["action"], "account.data_exported")
        self.assertEqual(event["object_id"], account.pk)
        for value in (email, phone, password):
            self.assertNotIn(value, self.stream.getvalue())

    def test_initiative_and_comment_moderation_log_statuses_only_after_commit(self):
        author = User.objects.create_user("+79140006502")
        moderator = User.objects.create_user("+79140006503", role=Role.MODERATOR)
        self.client.force_login(author)
        fields = {
            "title": "Скрытый заголовок", "description": "Скрытое описание", "solution": "Скрытое решение",
            "kind": Initiative.Kind.CONTEST,
            "category": Category.objects.get(slug="light").pk, "address": "Скрытый адрес",
            "territory": "gubinsky", "latitude": 62, "longitude": 129, "action": "submit",
        }
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("catalog:create"), fields)
            self.assertEqual(response.status_code, 302)
        idea = Initiative.objects.get()
        review = reverse("catalog:moderate", args=[idea.pk])
        payload = {
            "action": "publish", "reason": "Скрытая причина", "submission_id": idea.status_events.get().pk,
        }
        self.client.force_login(moderator)
        with self.captureOnCommitCallbacks(execute=True), transaction.atomic():
            self.assertEqual(self.client.post(review, payload).status_code, 302)
            transaction.set_rollback(True)
        self.assertEqual(len(self.events()), 2)
        idea.refresh_from_db()
        self.assertEqual(idea.status, Initiative.Status.IN_MODERATION)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(review, payload).status_code, 302)
            comment = Comment.objects.create(initiative=idea, author=author, text="Скрытый комментарий")
            report = CommentReport.objects.create(
                initiative=idea, comment=comment, reporter=author, reason="Скрытый текст жалобы",
            )
            response = self.client.post(reverse("catalog:review_comment", args=[comment.pk]), {"action": "publish"})
            self.assertEqual(response.status_code, 302)
            response = self.client.post(
                reverse("catalog:review_comment_report", args=[report.pk]), {"status": "processed"},
            )
            self.assertEqual(response.status_code, 302)
        actual = [
            (event["action"], event["user_id"], event["object_type"], event["object_id"],
             event.get("previous_status"), event["status"])
            for event in self.events()
        ]
        self.assertEqual(actual, [
            ("initiative.created", author.pk, "initiative", idea.pk, None, "DRAFT"),
            ("initiative.status_changed", author.pk, "initiative", idea.pk, "DRAFT", "IN_MODERATION"),
            ("initiative.status_changed", moderator.pk, "initiative", idea.pk, "IN_MODERATION", "PUBLISHED"),
            ("comment.moderated", moderator.pk, "comment", comment.pk, "pending", "approved"),
            ("comment_report.moderated", moderator.pk, "comment_report", report.pk, "pending", "processed"),
        ])
        self.assertNotIn("Скрыт", self.stream.getvalue())

    def test_vote_logs_round_and_account_once_without_option(self):
        now = timezone.now()
        organizer = User.objects.create_user("+79140006504", role=Role.ORGANIZER)
        voter = User.objects.create_user("+79140006505", gosuslugi_linked_at=now)
        idea = Initiative.objects.create(author=organizer, title="Двор", status=Initiative.Status.PUBLISHED)
        with self.captureOnCommitCallbacks(execute=True):
            round_ = polls.create_draft(
                organizer=organizer, initiative=idea, organizer_name="Команда", question="Вопрос",
                demo_review=True, purpose="Цель", results_use="Сводка",
                starts_at=now + timedelta(hours=1), ends_at=now + timedelta(hours=2),
            )
            self.assertIsNone(polls.transition(round_id=round_.pk, organizer=organizer, action="schedule"))
        self.client.force_login(voter)
        url = reverse("polls:vote", args=[round_.pk])
        payload = {"option": round_.options.first().pk, "csrfmiddlewaretoken": "token-not-for-log"}
        with patch("apps.polls.services.timezone.now", return_value=round_.starts_at):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.post(url, payload, HTTP_ACCEPT="application/json").status_code, 200)
                self.assertEqual(self.client.post(url, payload, HTTP_ACCEPT="application/json").status_code, 409)
        created, scheduled, vote = self.events()
        self.assertEqual(created["action"], "voting_round.created")
        self.assertEqual((scheduled["previous_status"], scheduled["status"]), ("DRAFT", "SCHEDULED"))
        vote.pop("timestamp")
        self.assertEqual(vote, {
            "logger": "golos.audit", "level": "INFO", "action": "vote.cast",
            "user_id": voter.pk, "object_type": "voting_round", "object_id": round_.pk,
        })

    def test_permission_and_csrf_logs_use_route_without_request_data(self):
        author = User.objects.create_user("+79140006506")
        other = User.objects.create_user("+79140006507")
        idea = Initiative.objects.create(author=author, title="Двор")
        review = reverse("catalog:moderate", args=[idea.pk])
        self.client.force_login(other)
        response = self.client.post(review + "?token=private-query", {"reason": "private-body"})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(reverse("catalog:submit", args=[idea.pk]))
        self.assertEqual(response.status_code, 404)

        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(other)
        response = csrf.post(review, HTTP_ORIGIN="https://private-origin.invalid")
        self.assertEqual(response.status_code, 403)
        denied, hidden, csrf_event = self.events()
        self.assertEqual((denied["action"], denied["route"], denied["status_code"]), (
            "permission_denied", "catalog:moderate", 403,
        ))
        self.assertEqual((denied["user_id"], denied["object_id"]), (other.pk, idea.pk))
        self.assertEqual((hidden["action"], hidden["object_type"], hidden["status_code"]), (
            "permission_denied", "initiative", 404,
        ))
        self.assertEqual((csrf_event["action"], csrf_event["route"], csrf_event["status_code"]), (
            "csrf_rejected", "catalog:moderate", 403,
        ))
        self.assertNotIn("private-", self.stream.getvalue())

    def test_framework_exception_and_runserver_arguments_are_not_serialized(self):
        try:
            raise ValueError("private-exception")
        except ValueError:
            logging.getLogger("django.request").exception("private-message", extra={"status_code": 500})
        logging.getLogger("django.server").info("GET /?token=%s", "private-url", extra={"status_code": 200})
        error, request = self.events()
        self.assertEqual((error["status_code"], error["error_type"]), (500, "ValueError"))
        self.assertEqual((request["action"], request["status_code"]), ("http_request", 200))
        self.assertNotIn("private-", self.stream.getvalue())
