from django.core.management.base import BaseCommand
from django.utils.translation import gettext_lazy as _

from apps.polls.contests import settle_due


class Command(BaseCommand):
    help = _("Фиксирует результаты завершившихся конкурсных туров.")

    def handle(self, *args, **options):
        settle_due()
