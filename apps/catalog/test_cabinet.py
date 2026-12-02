from django.db import IntegrityError, transaction
from django.test import Client, override_settings
from django.urls import reverse

from apps.polls.models import VotingRound
from apps.testing import CatalogCase

from .models import Favorite, Initiative

Status = Initiative.Status


class CatalogCabinetTests(CatalogCase):
    def test_cabinet_requires_login(self):
        idea = self.initiative(status=Status.PUBLISHED)
        login = reverse("accounts:login")
        for name in ("mine", "favorites"):
            with self.subTest(name=name):
                url = self.url(name)
                self.assertRedirects(self.client.get(url), f"{login}?next={url}")
        url = self.url("favorite", idea.pk)
        self.assertRedirects(self.client.post(url, {"action": "add"}), f"{login}?next={url}")
        self.assertFalse(Favorite.objects.exists())

    def test_cabinet_groups_only_own_initiatives_and_shows_active_voting(self):
        ideas = [self.initiative(status=state, title=f"Своя инициатива {state}") for state in Status]
        published = next(idea for idea in ideas if idea.status == Status.PUBLISHED)
        self.catalog_round(published, VotingRound.State.OPEN)
        outsider = self.initiative(status=Status.PUBLISHED, title="Чужая инициатива")
        Initiative.objects.filter(pk=outsider.pk).update(author=self.other)

        self.client.force_login(self.author)
        response = self.client.get(self.url("mine"), {"account": self.other.pk})
        self.assertIn("no-store", response.headers["Cache-Control"])
        groups = dict(response.context["groups"])
        for idea in ideas:
            with self.subTest(state=idea.status):
                self.assertEqual(groups[idea.get_status_display()], [{
                    "id": idea.pk, "title": idea.title, "status": idea.status, "voting": idea.pk == published.pk,
                }])
                self.assertContains(response, idea.title)
        self.assertNotContains(response, outsider.title)
        self.assertContains(response, "Идёт голосование")
        self.assertContains(response, self.url("favorites"))
        self.assertContains(response, reverse("accounts:profile"))

    def test_favorites_add_remove_and_update_voting_status(self):
        idea = self.initiative(status=Status.PUBLISHED)
        round_ = self.catalog_round(idea, VotingRound.State.OPEN)
        detail = self.url("detail", idea.pk)
        action = self.url("favorite", idea.pk)
        listing = self.url("favorites")
        self.client.force_login(self.author)
        self.assertContains(self.client.get(detail), "Добавить в избранное")
        self.assertEqual(self.client.get(action).status_code, 405)
        for _ in range(2):
            self.assertRedirects(self.client.post(action, {"action": "add"}), detail)
        self.assertEqual(Favorite.objects.filter(account=self.author, initiative=idea).count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Favorite.objects.create(account=self.author, initiative=idea)
        self.assertContains(self.client.get(detail), "Убрать из избранного")
        response = self.client.get(listing)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertContains(response, idea.title)
        self.assertContains(response, "Опубликовано")
        self.assertContains(response, "Идёт голосование")

        VotingRound.objects.filter(pk=round_.pk).update(state=VotingRound.State.CLOSED)
        self.assertContains(self.client.get(listing), "Без активного голосования")
        for _ in range(2):
            self.assertRedirects(self.client.post(action, {"action": "remove", "source": "favorites"}), listing)
        self.assertFalse(Favorite.objects.exists())
        self.assertContains(self.client.get(listing), "В избранном пока нет инициатив")

    def test_favorites_are_private_and_reject_unpublished_initiatives(self):
        idea = self.initiative(status=Status.PUBLISHED, title="Сохранённая идея")
        draft = self.initiative(title="Закрытая идея")
        Favorite.objects.create(account=self.author, initiative=idea)
        action = self.url("favorite", idea.pk)
        self.client.force_login(self.other)
        self.assertNotContains(self.client.get(self.url("favorites"), {"account": self.author.pk}), idea.title)
        self.assertContains(self.client.get(self.url("detail", idea.pk)), "Добавить в избранное")
        self.client.post(action, {"action": "remove", "account": self.author.pk})
        self.assertTrue(Favorite.objects.filter(account=self.author, initiative=idea).exists())
        self.assertEqual(self.client.post(self.url("favorite", draft.pk), {"action": "add"}).status_code, 404)
        self.assertFalse(Favorite.objects.filter(account=self.other).exists())

        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.other)
        self.assertEqual(csrf.post(action, {"action": "add"}).status_code, 403)
        with override_settings(CATALOG_WRITE_ENABLED=False):
            self.assertEqual(self.client.post(action, {"action": "add"}).status_code, 403)
        self.assertFalse(Favorite.objects.filter(account=self.other).exists())
