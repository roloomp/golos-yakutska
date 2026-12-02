from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.forms import PasswordResetForm
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import PasswordResetRequest
from apps.accounts.password_reset import RESET_EMAIL_TEMPLATE, RESET_SUBJECT_TEMPLATE, password_reset_available


class Command(BaseCommand):
    help = "Обрабатывает очередь писем для восстановления пароля."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT)
        PasswordResetRequest.objects.filter(created_at__lt=cutoff).delete()
        if not password_reset_available():
            return

        origin = urlsplit(settings.PASSWORD_RESET_ORIGIN)
        pending = list(PasswordResetRequest.objects.order_by("pk").values_list("pk", flat=True)[:50])
        for pk in pending:
            with transaction.atomic():
                request = PasswordResetRequest.objects.select_for_update(skip_locked=True).filter(pk=pk).first()
                if request is None:
                    continue
                form = PasswordResetForm({"email": request.email})
                if form.is_valid():
                    form.save(
                        domain_override=origin.netloc,
                        use_https=origin.scheme == "https",
                        email_template_name=RESET_EMAIL_TEMPLATE,
                        subject_template_name=RESET_SUBJECT_TEMPLATE,
                    )
                request.delete()
