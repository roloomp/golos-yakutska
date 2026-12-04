from datetime import timedelta
from getpass import getpass

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.catalog.demo_directions import seed_directions
from apps.catalog.local_addresses import find_address
from apps.catalog.models import Category, Comment, Initiative, Territory
from apps.polls import rounds
from apps.polls.models import VotingRound

# Oldest first, so that the lighting project opens the feed.
IDEAS = [
    ("gagarina", "yards", "gagarinsky", "ул. Гагарина, 12", "Скамейки для двора на Гагарина",
     "На пути от подъездов к остановке негде присесть и передохнуть.",
     "Поставить две скамейки со спинками вдоль дорожки и оставить удобный проход."),
    ("markha", "transport", "markha", "мкр. Марха, ул. Советская", "Безопасный переход в Мархе",
     "Зимой пешеходную дорожку у остановки заносит снегом, и людям приходится выходить на дорогу.",
     "Обозначить переход и включить подходы к остановке в маршрут уборки снега."),
    ("naberezhnaya", "spaces", "saisarsky", "озеро Сайсары, набережная", "Места для отдыха у озера Сайсары",
     "У озера гуляют семьи и пожилые жители. На длинном участке берега мало мест для отдыха.",
     "Установить скамейки и урны вдоль прогулочного маршрута, сохранив вид на воду."),
    ("poyarkova", "play", "tsentralny", "ул. Пояркова, 17, двор", "Обновить площадку на Пояркова",
     "У горки износилось покрытие, а рядом с качелями после оттепели скапливается вода.",
     "Заменить покрытие и добавить игровую зону для малышей."),
    ("lermontova", "light", "oktyabrsky", "ул. Лермонтова, 42, двор", "Осветить двор на Лермонтова",
     "Зимой темнеет рано. Вечером дорожку между подъездами почти не видно.",
     "Поставить дополнительные фонари вдоль пешеходной дорожки, "
     "чтобы домой было удобно возвращаться и детям, и взрослым."),
]
PEOPLE = (
    ("Айталина Семёнова", Role.RESIDENT), ("Николай Петров", Role.RESIDENT),
    ("Анна Алексеева", Role.MODERATOR), ("Михаил Егоров", Role.ORGANIZER),
)


class Command(BaseCommand):
    help = "Наполняет локальную базу вымышленными инициативами. Повторный запуск сохраняет голоса."

    def add_arguments(self, parser):
        parser.add_argument("--accounts", action="store_true", help="Настроить вход в демоаккаунты без пароля.")
        parser.add_argument(
            "--expanded", action="store_true", help="Добавить локальные примеры и демонстрационный конкурс.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if settings.PUBLIC_DEMO or not (settings.CATALOG_WRITE_ENABLED and settings.POLLS_WRITE_ENABLED):
            raise CommandError("Включите запись каталога и голосования в локальном режиме.")
        users = []
        password = None
        for n, (name, role) in enumerate(PEOPLE, start=1):
            phone = f"+7914000900{n}"
            user, created = User.objects.get_or_create(phone=phone, defaults={"display_name": name, "role": role})
            if not created and (user.display_name, user.role) != (name, role):
                raise CommandError("Номер демонстрационного аккаунта уже занят. Используйте отдельную демобазу.")
            if created:
                user.set_unusable_password()
                user.save(update_fields=["password"])
            if options["accounts"] and not user.has_usable_password():
                if password is None:
                    password = getpass("Придумайте пароль для тестовых аккаунтов (ввод скрыт): ")
                    try:
                        validate_password(password)
                    except ValidationError as error:
                        raise CommandError(" ".join(error.messages)) from None
                user.set_password(password)
                user.save(update_fields=["password"])
            users.append(user)
        ideas = {}
        categories = Category.objects.in_bulk({idea[1] for idea in IDEAS}, field_name="slug")
        territories = Territory.objects.in_bulk({idea[2] for idea in IDEAS})
        for index, (slug, category_slug, district, address, title, description, solution) in enumerate(IDEAS):
            idea, _ = Initiative.objects.get_or_create(demo_slug=slug, defaults={
                "author": users[index % 2], "category": categories.get(category_slug),
                "territory": territories.get(district), "address": address,
                "title": title, "description": description, "solution": solution, "status": Initiative.Status.PUBLISHED,
            })
            if idea.latitude is None and idea.longitude is None and idea.address == address:
                point = find_address(address.removesuffix(", двор"))
                if point:
                    idea.latitude, idea.longitude = point["latitude"], point["longitude"]
                    idea.save(update_fields=["latitude", "longitude"])
            ideas[slug] = idea
        for slug, text in (("lermontova", "Особенно нужен свет у поворота к третьему подъезду."),
                           ("poyarkova", "Было бы удобно добавить скамейку рядом с горкой.")):
            Comment.objects.get_or_create(initiative=ideas[slug], author=users[2], text=text,
                                          defaults={"state": Comment.State.APPROVED})
        organizer = users[3]
        now = timezone.now()
        for slug, question, finished in (
            ("lermontova", "Нужны ли дополнительные фонари во дворе на Лермонтова?", False),
            ("naberezhnaya", "Добавить скамейки на набережной озера Сайсары?", True),
        ):
            idea = ideas[slug]
            if VotingRound.objects.filter(ballot__initiative=idea, ballot__organizer=organizer).exists():
                continue
            round_ = rounds.create_draft(
                organizer=organizer, initiative=idea, organizer_name="Команда городского прототипа",
                question=question, demo_review=True, purpose="Узнать мнение жителей об этой инициативе.",
                results_use="Опубликуем сводку для дальнейшего обсуждения.",
                starts_at=now - timedelta(days=3), ends_at=now + timedelta(days=-1 if finished else 14),
            )
            # Seed a historical fixture without casting any votes on behalf of accounts.
            round_.state = VotingRound.State.CLOSED if finished else VotingRound.State.OPEN
            round_.save(update_fields=["state"])
            if finished:
                rounds.transition(round_id=round_.pk, organizer=organizer, action="publish")
        if options["expanded"]:
            created = seed_directions(residents=users[:2], moderator=users[2], organizer=organizer)
            self.stdout.write(self.style.SUCCESS(f"Добавлено инициатив по двум направлениям: {created}."))
        self.stdout.write(self.style.SUCCESS("Демонстрационная лента готова."))
