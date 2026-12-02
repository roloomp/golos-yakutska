from django.conf import settings
from django.utils import timezone

from apps.accounts.models import Role
from apps.catalog.models import Initiative

from .models import VotingRound

State = VotingRound.State


def public_rounds():
    return VotingRound.objects.filter(
        ballot__initiative__status=Initiative.Status.PUBLISHED,
    ).exclude(state=State.DRAFT)


def open_rounds():
    now = timezone.now()
    return public_rounds().filter(
        state__in=(State.SCHEDULED, State.OPEN),
        starts_at__lte=now, ends_at__gt=now,
    )


def is_organizer(account):
    return (
        settings.POLLS_WRITE_ENABLED
        and account.is_authenticated
        and account.is_active
        and account.role == Role.ORGANIZER
    )


def owns_ballot(round_, account):
    return is_organizer(account) and round_.ballot.organizer_id == account.pk
