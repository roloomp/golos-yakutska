from io import BytesIO, StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.polls.models import VotingRound

from .models import Category, Comment, Initiative, Photo, Territory


@override_settings(CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True, PUBLIC_DEMO=False, AI_BACKEND="example")
class CityPrototypeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = get_user_model().objects.create_user("+79140005101", display_name="Тестовый автор")
        cls.moderator = get_user_model().objects.create_user("+79140005102", role="MODERATOR")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.author)
        self.fields = {"title": "Свет на дорожке", "description": "На повороте темно.",
                       "solution": "Установить фонарь.", "address": "ул. Лермонтова, двор",
                       "category": Category.objects.get(slug="light").pk,
                       "territory": "gubinsky", "latitude": 62, "longitude": 129,
                       "action": "submit"}

    @staticmethod
    def upload():
        from PIL import Image
        output = BytesIO()
        Image.new("RGB", (48, 36), "blue").save(output, "PNG")
        return SimpleUploadedFile("test.png", output.getvalue(), content_type="image/png")

    def moderate(self, idea, action, reason=""):
        detail = self.client.get(reverse("catalog:detail", args=[idea.pk]))
        submission_id = detail.context["moderation_form"]["submission_id"].value()
        return self.client.post(reverse("catalog:moderate", args=[idea.pk]), {
            "action": action, "reason": reason, "submission_id": submission_id,
        })

    def test_submit_with_photos_then_moderate_and_discuss(self):
        self.client.post(reverse("catalog:create"), {**self.fields, "photos": [self.upload(), self.upload()]})
        idea = Initiative.objects.get()
        self.assertEqual(idea.status, Initiative.Status.IN_MODERATION)
        photo = reverse("catalog:photo", args=[idea.photos.first().pk])
        anonymous = Client()
        self.assertNotContains(anonymous.get(reverse("catalog:index")), idea.title)
        self.assertEqual(anonymous.get(photo).status_code, 404)
        self.assertEqual(self.client.get(photo).headers["Content-Type"], "image/jpeg")
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.get(photo).status_code, 200)
        self.assertEqual(self.moderate(idea, "publish").status_code, 302)
        self.assertEqual(anonymous.get(photo).status_code, 200)
        self.assertContains(anonymous.get(reverse("catalog:index"), {"q": "ЛЕРМОНТОВА"}), idea.title)
        self.client.force_login(self.author)
        target = reverse("catalog:detail", args=[idea.pk])
        text = "Соседям пригодится освещение."
        self.client.post(reverse("catalog:comment", args=[idea.pk]), {"text": text})
        self.assertContains(self.client.get(target), text)
        self.assertNotContains(anonymous.get(target), text)
        accept = reverse("catalog:review_comment", args=[Comment.objects.get().pk])
        self.assertEqual(self.client.post(accept, {"action": "publish"}).status_code, 403)
        self.client.force_login(self.moderator)
        self.assertContains(self.client.get(reverse("catalog:queue")), text)
        self.client.post(accept, {"action": "publish"})
        self.assertContains(anonymous.get(target), text)
        self.assertNotContains(anonymous.get(target), self.author.phone)

    def test_invalid_images_do_not_leave_partial_initiatives(self):
        url = reverse("catalog:create")
        bad = SimpleUploadedFile("wrong.jpg", b"unreadable", content_type="image/jpeg")
        response = self.client.post(url, {**self.fields, "photos": [self.upload(), bad]})
        self.assertIn("photos", response.context["form"].errors)
        self.assertFalse(Initiative.objects.exists())
        self.assertFalse(Photo.objects.exists())

    def test_replacing_returned_photos(self):
        self.client.post(reverse("catalog:create"), {**self.fields, "photos": self.upload()})
        idea = Initiative.objects.get()
        old_photo = idea.photos.get().pk
        self.client.force_login(self.moderator)
        self.assertEqual(self.moderate(idea, "return", "Замените фото.").status_code, 302)
        self.client.force_login(self.author)
        response = self.client.post(reverse("catalog:edit", args=[idea.pk]),
                                    {**self.fields, "remove_photos": [old_photo], "photos": self.upload()})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Photo.objects.filter(pk=old_photo).exists())
        self.assertFalse(idea.photos.get().approved)

    def test_repeatable_demo_and_vote_count(self):
        for _ in range(2):
            call_command("seed_city_demo", stdout=StringIO())
        self.assertEqual(Initiative.objects.count(), 5)
        self.assertEqual(VotingRound.objects.count(), 2)
        round_ = VotingRound.objects.get(state="OPEN")
        self.author.gosuslugi_linked_at = timezone.now()
        self.author.save(update_fields=["gosuslugi_linked_at"])
        detail = reverse("catalog:detail", args=[round_.ballot.initiative_id])
        result = self.client.post(reverse("polls:vote", args=[round_.pk]),
                                  {"return_to": "initiative", "option": round_.options.first().pk}, follow=True)
        self.assertContains(result, "Ваш голос учтён")
        self.assertContains(self.client.get(detail), "Участников: 1")
        self.assertContains(self.client.get(detail), "Итоги ещё не опубликованы")
        self.assertNotContains(self.client.get(detail), self.author.phone)

    def test_demo_commands_work_after_unused_territories_are_deleted(self):
        keys = ("gagarinsky", "avtodorozhny")
        Territory.objects.filter(pk__in=keys).delete()
        call_command("seed_city_demo", stdout=StringIO())
        organizer = get_user_model().objects.get(role="ORGANIZER")
        call_command("seed_poll_initiative", organizer.pk, stdout=StringIO())
        self.assertIsNone(Initiative.objects.get(demo_slug="gagarina").territory_id)
        self.assertIsNone(Initiative.objects.get(title__startswith="Демо: ").territory_id)
        self.assertFalse(Territory.objects.filter(pk__in=keys).exists())

    def test_public_voting_filter(self):
        call_command("seed_city_demo", stdout=StringIO())
        open_idea = VotingRound.objects.get(state="OPEN").ballot.initiative
        url = reverse("catalog:index")
        response = self.client.get(url, {"territory": "", "voting": "open"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.context["page"]], [open_idea.pk])
        response = self.client.get(url, {"territory": "", "voting": "discussion"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(open_idea.pk, [row["id"] for row in response.context["page"]])
