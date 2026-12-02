from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User

from .models import Comment, CommentReport, Initiative


@override_settings(CATALOG_WRITE_ENABLED=True)
class CommentReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user("+79140005401")
        cls.reporter = User.objects.create_user("+79140005402", display_name="Заявитель")
        cls.moderator = User.objects.create_user("+79140005403", role=Role.MODERATOR)
        cls.staff = User.objects.create_user("+79140005404", is_staff=True)
        cls.idea = Initiative.objects.create(author=cls.author, title="Двор", status=Initiative.Status.PUBLISHED)
        cls.comment = Comment.objects.create(
            initiative=cls.idea, author=cls.author, text="Проверяемый комментарий", state=Comment.State.APPROVED,
        )

    def report_url(self, comment=None):
        return reverse("catalog:report_comment", args=[self.idea.pk, (comment or self.comment).pk])

    def record(self, **kwargs):
        return CommentReport.objects.create(**{
            "comment": self.comment, "initiative": self.idea, "reporter": self.reporter, "reason": "Причина жалобы",
            **kwargs,
        })

    def test_moderation_lists_keep_constant_queries(self):
        self.client.force_login(self.moderator)
        for start, size in ((0, 1), (1, 4)):
            for index in range(start, size):
                Initiative.objects.create(
                    author=self.author, title=f"Заявка на модерации {index}", status=Initiative.Status.IN_MODERATION,
                )
                comment = Comment.objects.create(
                    initiative=self.idea, author=self.author, text=f"Скрытый комментарий {index}",
                )
                self.record(
                    comment=comment if index else None, status=CommentReport.Status.PROCESSED,
                    reviewer=self.moderator, reviewed_at=timezone.now(),
                )
            with self.subTest(size=size):
                with self.assertNumQueries(5):
                    reports = self.client.get(reverse("catalog:comment_reports"))
                with self.assertNumQueries(5):
                    queue = self.client.get(reverse("catalog:queue"))
                self.assertEqual(len(reports.context["page"]), size)
                self.assertContains(queue, "Скрытый комментарий", count=size)
                self.assertContains(queue, "Заявка на модерации", count=size)

    def test_submit_requires_login_reason_and_public_comment(self):
        url = self.report_url()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(self.client.post(url, {"reason": "Причина жалобы"}).status_code, 302)
        self.assertFalse(CommentReport.objects.exists())
        self.client.force_login(self.reporter)
        detail = reverse("catalog:detail", args=[self.idea.pk])
        self.assertContains(self.client.get(detail), url)
        self.assertContains(self.client.get(url), self.comment.text)
        for reason in ("", " \n ", "а" * 1001):
            with self.subTest(length=len(reason)):
                response = self.client.post(url, {"reason": reason})
                self.assertEqual(response.status_code, 400)
                self.assertIn("reason", response.context["form"].errors)
        pending = Comment.objects.create(initiative=self.idea, author=self.author, text="Скрытый текст")
        self.assertEqual(self.client.post(self.report_url(pending), {"reason": "Проверка"}).status_code, 404)
        forged = reverse("catalog:report_comment", args=[self.idea.pk + 1, self.comment.pk])
        self.assertEqual(self.client.post(forged, {"reason": "Проверка"}).status_code, 404)
        self.assertFalse(CommentReport.objects.exists())

        payload = {"reason": "  Причина жалобы  ", "reporter": self.author.pk}
        self.assertRedirects(self.client.post(url, payload), detail + "#discussion")
        report = CommentReport.objects.get()
        self.assertEqual((report.reason, report.reporter_id, report.comment_id, report.initiative_id),
                         ("Причина жалобы", self.reporter.pk, self.comment.pk, self.idea.pk))
        self.assertEqual(report.status, CommentReport.Status.PENDING)
        self.assertIsNotNone(report.created_at)
        response = Client().get(detail)
        self.assertContains(response, self.comment.text)
        self.assertNotContains(response, report.reason)
        self.assertNotContains(response, url)

    def test_duplicates_keep_original_reason_and_other_accounts_can_report(self):
        original = self.record()
        self.client.force_login(self.reporter)
        response = self.client.post(self.report_url(), {"reason": "Повторная жалоба"}, follow=True)
        self.assertContains(response, "Вы уже отправили жалобу")
        self.assertEqual(CommentReport.objects.get().reason, original.reason)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.record()
        self.client.force_login(self.staff)
        self.client.post(self.report_url(), {"reason": "Другое обращение"})
        self.assertEqual(CommentReport.objects.count(), 2)

    def test_review_is_moderator_only_post_and_csrf_protected(self):
        report = self.record()
        queue = reverse("catalog:comment_reports")
        review = reverse("catalog:review_comment_report", args=[report.pk])
        self.assertEqual(self.client.get(queue).status_code, 302)
        self.assertEqual(self.client.post(review, {"status": "processed"}).status_code, 302)
        for account in (self.reporter, self.staff):
            with self.subTest(account=account.pk):
                self.client.force_login(account)
                self.assertEqual(self.client.get(queue).status_code, 403)
                self.assertEqual(self.client.post(review, {"status": "processed"}).status_code, 403)
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.get(review).status_code, 405)
        self.assertEqual(self.client.post(review, {"status": "pending"}).status_code, 400)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.moderator)
        self.assertEqual(csrf.post(review, {"status": "processed"}).status_code, 403)
        with override_settings(CATALOG_WRITE_ENABLED=False):
            self.assertEqual(self.client.get(queue).status_code, 403)
            self.assertEqual(self.client.post(review, {"status": "processed"}).status_code, 403)
        report.refresh_from_db()
        self.assertEqual(report.status, CommentReport.Status.PENDING)

    def test_review_records_result_and_comment_link_survives_pagination(self):
        first = self.record()
        second = self.record(reporter=self.staff, reason="Вторая причина")
        Comment.objects.bulk_create([
            Comment(initiative=self.idea, author=self.author, text=f"Комментарий {index}", state=Comment.State.APPROVED)
            for index in range(10)
        ])
        self.client.force_login(self.moderator)
        queue = reverse("catalog:comment_reports")
        detail = reverse("catalog:detail", args=[self.idea.pk])
        comment_url = reverse("catalog:comment_detail", args=[self.idea.pk, self.comment.pk])
        self.assertContains(self.client.get(reverse("catalog:queue")), queue)
        response = self.client.get(queue)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertContains(response, first.reason)
        self.assertContains(response, self.reporter.public_name)
        self.assertNotContains(response, self.reporter.phone)
        self.assertContains(response, f"{comment_url}#comment-{self.comment.pk}")
        self.assertContains(response, detail)
        self.assertNotContains(self.client.get(detail), self.comment.text)
        self.assertContains(self.client.get(comment_url), self.comment.text)

        for report, status in ((first, CommentReport.Status.PROCESSED), (second, CommentReport.Status.REJECTED)):
            review = reverse("catalog:review_comment_report", args=[report.pk])
            self.assertRedirects(self.client.post(review, {"status": status}), queue)
            report.refresh_from_db()
            self.assertEqual((report.status, report.reviewer_id), (status, self.moderator.pk))
            self.assertIsNotNone(report.reviewed_at)
        original_date = first.reviewed_at
        review = reverse("catalog:review_comment_report", args=[first.pk])
        self.client.post(review, {"status": "rejected"})
        first.refresh_from_db()
        self.assertEqual((first.status, first.reviewed_at), (CommentReport.Status.PROCESSED, original_date))
        self.comment.refresh_from_db()
        self.assertEqual(self.comment.state, Comment.State.APPROVED)

        Comment.objects.filter(pk=self.comment.pk).update(state=Comment.State.REJECTED)
        self.assertEqual(Client().get(comment_url).status_code, 404)
        self.assertContains(self.client.get(comment_url), self.comment.text)
        self.comment.delete()
        first.refresh_from_db()
        self.assertIsNone(first.comment_id)
        self.assertEqual(first.status, CommentReport.Status.PROCESSED)
        self.assertContains(self.client.get(queue), "Комментарий удалён.")
