from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import Role
from apps.catalog.models import Category, Initiative, Territory
from apps.polls import rounds
from apps.polls import rounds as polls

Status = Initiative.Status


def account(number, *, eligible=True, role=Role.RESIDENT):
    return get_user_model().objects.create_user(
        phone=f"+79140000{number:03d}",
        role=role,
        gosuslugi_linked_at=timezone.now() if eligible else None,
    )


def create_round(organizer, initiative, moment):
    return rounds.create_draft(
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
    rounds.transition(round_id=round_.pk, organizer=organizer, action="schedule")
    return organizer, initiative, round_


def user(number, role=Role.RESIDENT):
    return get_user_model().objects.create_user(phone=f"+79141110{number:03}", role=role)


@override_settings(CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True)
class CatalogCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = user(1)
        cls.other = user(2)
        cls.moderator = user(3, Role.MODERATOR)
        cls.organizer = user(4, Role.ORGANIZER)
        cls.territory = Territory.objects.get(pk="avtodorozhny")
        cls.second_territory = Territory.objects.get(pk="gagarinsky")
        cls.yards = Category.objects.get(slug="yards")
        cls.transport = Category.objects.get(slug="transport")

    def url(self, name, pk=None):
        return reverse(f"catalog:{name}", args=[pk] if pk is not None else [])

    def data(self, **kwargs):
        return {
            "title": "Освещение двора",
            "kind": Initiative.Kind.CONTEST,
            "description": "Установить фонари во дворе.",
            "territory": self.territory.pk,
            "latitude": "62.028100",
            "longitude": "129.732500",
            **kwargs,
        }

    def initiative(self, *, status=Status.DRAFT, **kwargs):
        fields = self.data(**kwargs)
        fields["kind"] = kwargs.get("kind", "")
        fields["territory_id"] = fields.pop("territory")
        return Initiative.objects.create(author=self.author, status=status, **fields)

    def catalog_round(self, initiative, state, *, count=None):
        now = timezone.now()
        round_ = polls.create_draft(
            organizer=self.organizer, initiative=initiative, question="Поддерживаете инициативу?",
            organizer_name="Тестовый организатор", demo_review=True, purpose="Сбор мнений",
            results_use="Подготовить сводку", starts_at=now - timedelta(hours=1),
            ends_at=now + timedelta(hours=1),
        )
        round_.state = state
        if count is not None:
            round_.published_counts = {str(round_.options.first().pk): count}
        round_.save(update_fields=["state", "published_counts"])
        return round_


@override_settings(CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True, PUBLIC_DEMO=False, AI_BACKEND="example")
class CityCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = get_user_model().objects.create_user("+79140005101", display_name="Тестовый автор")
        cls.moderator = get_user_model().objects.create_user("+79140005102", role="MODERATOR")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.author)
        self.fields = {"title": "Свет на дорожке", "description": "На повороте темно.",
                       "kind": Initiative.Kind.CONTEST,
                       "solution": "Установить фонарь.", "address": "ул. Лермонтова, двор",
                       "category": Category.objects.get(slug="light").pk,
                       "territory": "gubinsky", "latitude": 62, "longitude": 129,
                       "action": "submit"}

    @staticmethod
    def upload(image_format="PNG", size=(48, 36), **metadata):
        with BytesIO() as output:
            Image.new("RGB", size, "blue").save(output, image_format, **metadata)
            return SimpleUploadedFile(
                f"test.{image_format.lower()}", output.getvalue(), content_type=f"image/{image_format.lower()}",
            )

    def moderate(self, idea, action, reason=""):
        detail = self.client.get(reverse("catalog:detail", args=[idea.pk]))
        submission_id = detail.context["moderation_form"]["submission_id"].value()
        return self.client.post(reverse("catalog:moderate", args=[idea.pk]), {
            "action": action, "reason": reason, "submission_id": submission_id,
        })


@override_settings(PUBLIC_DEMO=False, CATALOG_WRITE_ENABLED=True, POLLS_WRITE_ENABLED=True)
class CheckpointCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer, cls.idea, cls.round = fixtures()
        cls.user = account(2)
        cls.idea.territory_id = "gubinsky"
        cls.idea.citywide = True
        cls.idea.save()
        cls.other = Initiative.objects.create(
            author=cls.organizer, title="Пешеходная дорожка", description="Описание",
            territory_id="gagarinsky", status=Initiative.Status.PUBLISHED,
        )
        other_round = create_round(cls.organizer, cls.other, timezone.now())
        other_round.ballot.question = "Добавить дорожку?"
        other_round.ballot.save()
        rounds.transition(round_id=other_round.pk, organizer=cls.organizer, action="schedule")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.user)
