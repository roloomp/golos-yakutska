import logging
import sys
import time
from datetime import timedelta
from smtplib import SMTPRecipientsRefused, SMTPResponseException
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.forms import PasswordResetForm
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.db import close_old_connections, transaction
from django.template.loader import render_to_string
from django.utils import timezone

from apps.accounts.models import PasswordResetRequest
from apps.accounts.password_reset import RESET_EMAIL_TEMPLATE, RESET_SUBJECT_TEMPLATE, password_reset_available
from config.audit import log_committed


class QueuedPasswordResetForm(PasswordResetForm):
    delivery_status = "no_eligible_account"
    smtp_code = None

    def send_mail(
        self, subject_template_name, email_template_name, context, from_email, to_email, html_email_template_name=None,
    ):
        subject = "".join(render_to_string(subject_template_name, context).splitlines())
        body = render_to_string(email_template_name, context)
        self.delivery_status = "send_failed"
        try:
            if send_mail(subject, body, from_email, [to_email]):
                self.delivery_status = "accepted_by_mail_backend"
        except SMTPRecipientsRefused as error:
            self.smtp_code = next(iter(error.recipients.values()), (None,))[0]
        except SMTPResponseException as error:
            self.smtp_code = error.smtp_code
        except Exception as error:
            # The exception text can contain the recipient, sender or message.
            self.delivery_status = f"send_failed:{type(error).__name__}"


class Command(BaseCommand):
    help = "Обрабатывает очередь писем для восстановления пароля."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop", action="store_true", help="Не завершаться, а проверять очередь каждые --interval секунд.",
        )
        parser.add_argument("--interval", type=int, default=5, help="Пауза между проверками в режиме --loop, секунды.")

    def handle(self, *args, **options):
        if not options["loop"]:
            self.process()
            return
        interval = max(options["interval"], 1)
        try:
            while True:
                try:
                    self.process()
                except Exception as error:  # сбой SMTP или базы не должен останавливать показ
                    # В журнал идёт только тип ошибки: в тексте могут быть адреса почты.
                    sys.stderr.write(f"Не удалось обработать очередь писем: {type(error).__name__}\n")
                    close_old_connections()
                time.sleep(interval)
        except KeyboardInterrupt:
            return

    def process(self):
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
                form = QueuedPasswordResetForm({"email": request.email})
                if form.is_valid():
                    form.save(
                        domain_override=origin.netloc,
                        use_https=origin.scheme == "https",
                        email_template_name=RESET_EMAIL_TEMPLATE,
                        subject_template_name=RESET_SUBJECT_TEMPLATE,
                    )
                    log_committed(
                        "account.password_reset_email_processed",
                        status=form.delivery_status,
                        status_code=form.smtp_code,
                        level=logging.WARNING if form.delivery_status.startswith("send_failed") else logging.INFO,
                    )
                request.delete()
