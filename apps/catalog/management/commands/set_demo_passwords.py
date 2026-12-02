from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import User

DEMO_PHONES = [
    "+79140009001",
    "+79140009002",
    "+79140009003",
    "+79140009004",
]


class Command(BaseCommand):
    help = "Устанавливает общий пароль для демоаккаунтов."

    @transaction.atomic
    def handle(self, *args, **options):
        password = getpass("Новый пароль: ")
        confirmation = getpass("Повторите пароль: ")

        if password != confirmation:
            raise CommandError("Пароли не совпадают.")

        try:
            validate_password(password)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from None

        users = list(User.objects.filter(phone__in=DEMO_PHONES))

        if len(users) != len(DEMO_PHONES):
            raise CommandError("Не все четыре демоаккаунта найдены.")

        for user in users:
            user.set_password(password)
            user.save(update_fields=["password"])

        self.stdout.write(
            self.style.SUCCESS(
                f"Пароль успешно установлен для {len(users)} демоаккаунтов."
            )
        )
