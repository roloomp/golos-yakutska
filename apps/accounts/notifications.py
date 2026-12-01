from django.utils import timezone

from apps.catalog.models import Favorite
from apps.polls.models import VotingRound

from .models import Notification

Kind = Notification.Kind


def inbox(account):
    return Notification.objects.filter(recipient=account, available_at__lte=timezone.now())


def notify_initiative_status(event, recipient_id):
    Notification.objects.get_or_create(
        recipient_id=recipient_id, status_event=event,
        defaults={"kind": Kind.INITIATIVE_STATUS, "available_at": event.created_at},
    )


def _round_notifications(round_, recipient_id, *, after=None):
    for kind, at in ((Kind.ROUND_STARTED, round_.starts_at), (Kind.ROUND_ENDED, round_.ends_at)):
        if after is None or at > after:
            yield Notification(recipient_id=recipient_id, round=round_, kind=kind, available_at=at)


def schedule_round_notifications(round_, initiative):
    recipients = set(Favorite.objects.filter(initiative=initiative).values_list("account_id", flat=True))
    recipients.update((initiative.author_id, round_.ballot.organizer_id))
    Notification.objects.bulk_create(
        [item for recipient_id in recipients for item in _round_notifications(round_, recipient_id)],
        ignore_conflicts=True,
    )


def sync_favorite_notifications(initiative, account_id, *, added):
    now = timezone.now()
    if added:
        rounds = VotingRound.objects.filter(
            ballot__initiative=initiative, state__in=(VotingRound.State.SCHEDULED, VotingRound.State.OPEN),
            ends_at__gt=now,
        )
        Notification.objects.bulk_create(
            [item for round_ in rounds for item in _round_notifications(round_, account_id, after=now)],
            ignore_conflicts=True,
        )
    elif initiative.author_id != account_id:
        Notification.objects.filter(
            recipient_id=account_id, round__ballot__initiative=initiative, available_at__gt=now,
        ).exclude(round__ballot__organizer_id=account_id).delete()
