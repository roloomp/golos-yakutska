from django.utils import timezone

from .models import Notification

Kind = Notification.Kind


def inbox(account):
    return Notification.objects.filter(recipient=account, available_at__lte=timezone.now())


def notify_initiative_status(event, recipient_id):
    Notification.objects.get_or_create(
        recipient_id=recipient_id, status_event=event,
        defaults={"kind": Kind.INITIATIVE_STATUS, "available_at": event.created_at},
    )
