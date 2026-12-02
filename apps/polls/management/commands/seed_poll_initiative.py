import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Role
from apps.catalog.models import Initiative, Territory


class Command(BaseCommand):
    help = "Добавляет опубликованную демонстрационную инициативу для настройки голосования."

    def add_arguments(self, parser):
        parser.add_argument("organizer_id", type=int)

    @transaction.atomic
    def handle(self, *args, organizer_id, **options):
        if not settings.POLLS_WRITE_ENABLED:
            raise CommandError("Для контролируемого контура включите POLLS_WRITE_ENABLED.")
        organizer = get_user_model().objects.select_for_update().filter(
            pk=organizer_id, is_active=True, role=Role.ORGANIZER
        ).first()
        if organizer is None:
            raise CommandError("Укажите ID активного тестового организатора.")
        source = Path(settings.BASE_DIR, "data", "source", "example_init_Yakutsk.json")
        fixture = json.loads(source.read_text(encoding="utf-8"))
        initiative, _ = Initiative.objects.get_or_create(
            author=organizer,
            title=f"Демо: {fixture['title']}",
            defaults={
                "description": fixture["description"],
                "territory": Territory.objects.filter(pk="avtodorozhny").first(),
                "status": Initiative.Status.PUBLISHED,
            },
        )
        self.stdout.write(f"Демонстрационная инициатива №{initiative.pk}")
