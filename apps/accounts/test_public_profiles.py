from datetime import timedelta

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Category, Comment, Initiative, StatusEvent

from .models import Role, User


@override_settings(PUBLIC_DEMO=False, CATALOG_WRITE_ENABLED=True)
class PublicProfileTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user(
            "+79141113001", display_name="Автор идей", territory_id="gagarinsky",
            gosuslugi_linked_at=timezone.now(), recovery_code_hash="a" * 64,
        )
        cls.viewer = User.objects.create_user("+79141113002", display_name="Другой житель")
        cls.moderator = User.objects.create_user("+79141113003", role=Role.MODERATOR)
        cls.idea = Initiative.objects.create(
            author=cls.author, status=Initiative.Status.PUBLISHED, title="Пешеходная дорожка",
            category=Category.objects.get(slug="transport"),
        )
        cls.target = Initiative.objects.create(
            author=cls.viewer, status=Initiative.Status.PUBLISHED, title="Свет в парке",
        )
        cls.now = timezone.now()
        publication = StatusEvent.objects.create(
            initiative=cls.idea, actor=cls.moderator, previous_status=Initiative.Status.IN_MODERATION,
            next_status=Initiative.Status.PUBLISHED, reason="Служебное решение о публикации",
        )
        StatusEvent.objects.filter(pk=publication.pk).update(created_at=cls.now - timedelta(days=1))
        cls.approved = Comment.objects.create(
            author=cls.author, initiative=cls.target, state=Comment.State.APPROVED,
            text="Публичный комментарий", published_at=cls.now,
        )

    def public_url(self, user):
        return reverse("accounts:public_profile", args=[user.pk])

    def test_guest_sees_only_public_profile_fields_and_actions(self):
        for status, title in (
            (Initiative.Status.DRAFT, "Личный черновик"),
            (Initiative.Status.IN_MODERATION, "Заявка на проверке"),
            (Initiative.Status.NEEDS_REVISION, "Заявка на доработке"),
        ):
            private = Initiative.objects.create(author=self.author, status=status, title=title)
        hidden_target = Comment.objects.create(
            initiative=private, author=self.author, state=Comment.State.APPROVED, text="Комментарий к черновику",
        )
        hidden = [hidden_target]
        for state in (Comment.State.PENDING, Comment.State.REJECTED):
            hidden.append(Comment.objects.create(initiative=self.target, author=self.author, state=state,
                                                 text=f"Служебный комментарий {state}"))
        url = self.public_url(self.author)
        response = self.client.get(url)
        self.assertContains(response, self.author.display_name)
        self.assertContains(response, self.idea.title)
        self.assertContains(response, self.idea.category.name)
        self.assertContains(response, self.target.title)
        expected_link = reverse("catalog:comment_detail", args=[self.target.pk, self.approved.pk])
        self.assertContains(response, f'{expected_link}#comment-{self.approved.pk}')
        self.assertEqual(list(response.context["activity_page"]), [
            {"id": self.approved.pk, "kind": "comment", "target_id": self.target.pk,
             "title": self.target.title, "date": self.now},
            {"id": self.idea.pk, "kind": "initiative", "target_id": self.idea.pk,
             "title": self.idea.title, "date": self.now - timedelta(days=1)},
        ])
        for item in hidden:
            self.assertNotContains(response, reverse("catalog:comment_detail", args=[item.initiative_id, item.pk]))
        for secret in (
            self.author.phone, self.author.password, self.author.recovery_code_hash, self.author.territory.name,
            "Личный черновик", "Заявка на проверке", "Заявка на доработке", "Служебное решение о публикации",
        ):
            self.assertNotContains(response, secret)
        for account in (self.author, self.viewer, self.moderator):
            self.client.force_login(account)
            authenticated = self.client.get(url)
            self.assertEqual(list(authenticated.context["activity_page"]), list(response.context["activity_page"]))
            self.assertNotContains(authenticated, self.author.phone)
            self.assertNotContains(authenticated, "Служебное решение о публикации")

    def test_account_with_only_public_comment_has_profile_until_comment_is_hidden(self):
        commenter = User.objects.create_user("+79141113004")
        comment = Comment.objects.create(
            author=commenter, initiative=self.idea, state=Comment.State.PENDING, text="Здесь нужен свет",
        )
        url = self.public_url(commenter)
        self.assertEqual(self.client.get(url).status_code, 404)
        comment.state = Comment.State.APPROVED
        comment.save(update_fields=["state"])
        response = self.client.get(url)
        self.assertContains(response, commenter.public_name)
        self.assertContains(response, "Пока нет опубликованных инициатив.")
        self.assertNotContains(response, commenter.phone)
        self.assertEqual(list(response.context["activity_page"])[0]["date"], comment.created_at)
        comment.delete()
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(reverse("accounts:public_profile", args=[999999])).status_code, 404)

    def test_public_profile_links_and_private_mutations(self):
        url = self.public_url(self.author)
        self.assertContains(self.client.get(reverse("catalog:index")), url)
        for item in (self.idea, self.target):
            self.assertContains(self.client.get(reverse("catalog:detail", args=[item.pk])), url)
        profile = reverse("accounts:profile")
        self.assertRedirects(self.client.get(profile), reverse("accounts:login") + f"?next={profile}")
        self.client.force_login(self.author)
        owned = self.client.get(profile)
        self.assertContains(owned, self.author.phone)
        self.assertContains(owned, url)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url, {"display_name": "Подмена"}).status_code, 405)
        self.assertNotContains(self.client.get(profile, {"user_id": self.author.pk}), self.author.phone)
        self.assertRedirects(self.client.post(profile, {
            "display_name": "Новое имя", "user_id": self.author.pk, "phone": self.author.phone,
        }), profile)
        self.author.refresh_from_db()
        self.viewer.refresh_from_db()
        self.assertEqual(self.author.display_name, "Автор идей")
        self.assertEqual(self.viewer.display_name, "Новое имя")

    def test_activity_and_initiatives_have_independent_pagination(self):
        Initiative.objects.bulk_create([
            Initiative(author=self.author, status=Initiative.Status.PUBLISHED, title=f"Инициатива {i}")
            for i in range(10)
        ])
        response = Client().get(self.public_url(self.author), {"initiatives_page": 2, "activity_page": 2})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["initiatives_page"]), 1)
        self.assertEqual(len(response.context["activity_page"]), 2)
        self.assertContains(response, "initiatives_page=1&amp;activity_page=2#initiatives")
        self.assertContains(response, "initiatives_page=2&amp;activity_page=1#activity")
