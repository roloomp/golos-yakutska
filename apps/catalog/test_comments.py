from datetime import timedelta
from uuid import uuid4

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role, User

from .models import Comment, Initiative


@override_settings(CATALOG_WRITE_ENABLED=True)
class CommentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user("+79140005301", display_name="Автор")
        cls.other = User.objects.create_user("+79140005302", is_staff=True)
        cls.moderator = User.objects.create_user("+79140005303", role=Role.MODERATOR)
        cls.idea = Initiative.objects.create(author=cls.author, title="Двор", status=Initiative.Status.PUBLISHED)

    def url(self, name, *args):
        return reverse(f"catalog:{name}", args=[self.idea.pk, *args])

    def create_comment(self, **kwargs):
        return Comment.objects.create(initiative=self.idea, author=self.author, **kwargs)

    def test_create_validates_text_and_retries_only_once(self):
        self.client.force_login(self.author)
        detail = self.url("detail")
        form = self.client.get(detail).context["comment_form"]
        submission_id = form["submission_id"].value()
        self.assertIsNotNone(submission_id)
        for invalid in ("", " \n ", "а" * 1501):
            with self.subTest(length=len(invalid)):
                response = self.client.post(self.url("comment"), {"text": invalid, "submission_id": submission_id})
                self.assertEqual(response.status_code, 400)
                self.assertIn("text", response.context["comment_form"].errors)
        self.assertFalse(Comment.objects.exists())

        payload = {"text": "  Новый комментарий  ", "submission_id": submission_id}
        for _ in range(2):
            self.assertRedirects(self.client.post(self.url("comment"), payload), detail + "#discussion")
        item = Comment.objects.get()
        self.assertEqual(item.text, "Новый комментарий")
        self.assertEqual(item.state, Comment.State.PENDING)
        self.assertIsNone(item.edited_at)
        self.assertNotContains(Client().get(detail), item.text)
        self.client.post(self.url("comment"), {**payload, "submission_id": uuid4()})
        self.assertEqual(Comment.objects.count(), 2)

    def test_edit_requeues_and_only_current_revision_can_be_approved(self):
        item = self.create_comment(text="Первый текст", state=Comment.State.APPROVED)
        edit = self.url("edit_comment", item.pk)
        detail = self.url("detail")
        review = reverse("catalog:review_comment", args=[item.pk])
        self.client.force_login(self.author)
        self.assertContains(self.client.get(edit), item.text)
        self.assertEqual(self.client.post(edit, {"text": " "}).status_code, 400)
        item.refresh_from_db()
        self.assertIsNone(item.edited_at)

        self.assertRedirects(self.client.post(edit, {"text": item.text}), detail + "#discussion")
        item.refresh_from_db()
        self.assertEqual(item.state, Comment.State.APPROVED)
        self.assertIsNone(item.edited_at)
        payload = {"text": "Исправленный текст"}
        self.assertRedirects(self.client.post(edit, payload), detail + "#discussion")
        item.refresh_from_db()
        first_edit = item.edited_at
        self.assertIsNotNone(first_edit)
        self.assertEqual(item.state, Comment.State.PENDING)
        self.assertEqual(item.published_at, item.created_at)
        self.assertContains(self.client.get(detail), "Изменён")
        self.assertNotContains(Client().get(detail), payload["text"])
        self.client.post(edit, payload)
        item.refresh_from_db()
        self.assertEqual(item.edited_at, first_edit)

        revision = self.client.get(edit).context["form"]["revision"].value()
        self.client.post(edit, {"text": "Последний текст", "revision": revision})
        self.assertRedirects(self.client.post(edit, payload), edit)
        item.refresh_from_db()
        self.assertEqual(item.text, "Последний текст")
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.post(review, {"action": "publish", "revision": revision}).status_code, 404)
        queue = self.client.get(reverse("catalog:queue"))
        with timezone.override("Asia/Yakutsk"):
            current_revision = timezone.localtime(item.edited_at).isoformat()
        self.assertContains(queue, f'name="revision" value="{current_revision}"')
        self.assertEqual(self.client.post(review, {"action": "publish", "revision": current_revision}).status_code, 302)
        self.assertContains(Client().get(detail), item.text)
        item.refresh_from_db()
        self.assertEqual(item.published_at, item.created_at)

    def test_edit_and_delete_permissions_and_comment_scope(self):
        item = self.create_comment(text="Текст владельца", state=Comment.State.APPROVED)
        edit = self.url("edit_comment", item.pk)
        delete = self.url("delete_comment", item.pk)
        self.assertEqual(self.client.get(edit).status_code, 302)
        self.assertEqual(self.client.post(delete).status_code, 302)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(edit).status_code, 404)
        self.assertEqual(self.client.post(edit, {"text": "Чужая правка"}).status_code, 404)
        self.assertEqual(self.client.post(delete).status_code, 404)
        item.refresh_from_db()
        self.assertEqual(item.text, "Текст владельца")

        self.client.force_login(self.moderator)
        self.assertEqual(self.client.post(edit, {"text": "Правка модератора"}).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.text, "Правка модератора")
        self.assertEqual(self.client.get(delete).status_code, 405)
        self.assertEqual(self.client.post(reverse("catalog:delete_comment", args=[self.idea.pk + 1, item.pk]))
                         .status_code, 404)
        self.assertRedirects(self.client.post(delete), self.url("detail") + "#discussion")
        self.assertEqual(self.client.post(delete).status_code, 404)

        own = self.create_comment(text="Удаление автором")
        self.client.force_login(self.author)
        delete = self.url("delete_comment", own.pk)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.author)
        self.assertEqual(csrf.post(delete).status_code, 403)
        with override_settings(CATALOG_WRITE_ENABLED=False):
            self.assertEqual(self.client.post(delete).status_code, 404)
        self.assertRedirects(self.client.post(delete), self.url("detail") + "#discussion")
        self.assertFalse(Comment.objects.exists())

    def test_publication_date_sort_pagination_and_visibility(self):
        now = timezone.now()
        public = [self.create_comment(
            text=f"Комментарий {index:02}", state=Comment.State.APPROVED,
            published_at=now - timedelta(days=index),
        ) for index in range(12)]
        hidden = self.create_comment(text="Текст на проверке")
        url = self.url("detail")
        newest = self.client.get(url, {"q": "Двор"})
        self.assertEqual([item["id"] for item in newest.context["comments"]], [item.pk for item in public[:10]])
        self.assertEqual(newest.context["comments"].paginator.count, 12)
        self.assertNotContains(newest, hidden.text)
        oldest = self.client.get(url, {"comments_sort": "oldest", "q": "Двор"})
        self.assertEqual([item["id"] for item in oldest.context["comments"]], [item.pk for item in public[:1:-1]])
        self.assertContains(oldest, "comments_sort=oldest&amp;comments_page=2#discussion")
        last = self.client.get(url, {"comments_sort": "oldest", "comments_page": 2})
        self.assertEqual([item["id"] for item in last.context["comments"]], [public[1].pk, public[0].pk])
        invalid = self.client.get(url, {"comments_sort": "wrong", "comments_page": "wrong"})
        self.assertEqual(invalid.context["comments"].number, 1)
        self.assertEqual(invalid.context["comments"][0]["id"], public[0].pk)
        self.client.force_login(self.author)
        self.assertContains(self.client.get(url), hidden.text)
