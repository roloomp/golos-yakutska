from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext

from .models import Ballot, Vote, VotingOption, VotingRound


def ensure_support_round(initiative, moderator):
    ballot, created = Ballot.objects.get_or_create(
        initiative=initiative, kind=Ballot.Kind.LOCAL,
        defaults={
            "organizer": moderator, "organizer_name": gettext("Модерация"),
            "question": gettext("Поддержка локальной инициативы"),
        },
    )
    if created:
        round_ = VotingRound.objects.create(ballot=ballot, starts_at=timezone.now(), state=VotingRound.State.OPEN)
        VotingOption.objects.create(round=round_, choice=VotingOption.Choice.SUPPORT)


def support_votes():
    return Vote.objects.filter(round__ballot__kind=Ballot.Kind.LOCAL)


def group_votes(initiative_id):
    return support_votes().filter(
        Q(round__ballot__initiative_id=initiative_id)
        | Q(round__ballot__initiative__merged_into_id=initiative_id),
    )
