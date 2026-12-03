from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import Role
from apps.catalog.models import Initiative

from .models import Ballot, VotingRound

State = VotingRound.State


def public_rounds():
    return VotingRound.objects.filter(
        Q(ballot__kind=Ballot.Kind.CONTEST)
        | Q(ballot__initiative__status=Initiative.Status.PUBLISHED, ballot__kind=Ballot.Kind.LEGACY)
        | Q(ballot__kind=Ballot.Kind.LOCAL, ballot__initiative__status=Initiative.Status.PUBLISHED,
            ballot__initiative__merged_into__isnull=True),
    ).exclude(state=State.DRAFT)


def open_rounds():
    now = timezone.now()
    return public_rounds().filter(
        state__in=(State.SCHEDULED, State.OPEN),
        starts_at__lte=now,
    ).filter(Q(ends_at__gt=now) | Q(ends_at__isnull=True))


def is_organizer(account):
    return (
        settings.POLLS_WRITE_ENABLED
        and account.is_authenticated
        and account.is_active
        and account.role == Role.ORGANIZER
    )


def owns_ballot(round_, account):
    return is_organizer(account) and round_.ballot.organizer_id == account.pk
