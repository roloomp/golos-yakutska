from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Value
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.debug import sensitive_variables

from apps.accounts.services import NOT_ELIGIBLE, is_eligible_to_vote
from config.audit import log_committed

from .local import group_votes
from .models import Ballot, ContestCycle, Vote, VotingOption, VotingRound
from .services import public_rounds

ALREADY_VOTED = "ALREADY_VOTED"
VOTING_CLOSED = "VOTING_CLOSED"
INVALID_OPTION = "INVALID_OPTION"
VOTE_ERRORS = {
    ALREADY_VOTED: (409, _("Вы уже голосовали")),
    VOTING_CLOSED: (409, _("Голосование завершено")),
    NOT_ELIGIBLE: (403, _("Подключите Госуслуги в профиле, чтобы голосовать")),
    INVALID_OPTION: (400, _("Недействительный вариант.")),
}


def with_participation(rounds, account):
    has_voted = Value(False)
    if account.is_authenticated:
        has_voted = Exists(Vote.objects.filter(round_id=OuterRef("pk"), account_id=account.pk))
    return rounds.annotate(viewer_has_voted=has_voted)


def participation(round_, account):
    has_voted = round_.viewer_has_voted
    if not has_voted and account.is_authenticated and round_.ballot.kind == Ballot.Kind.LOCAL:
        has_voted = group_votes(round_.ballot.initiative_id).filter(account_id=account.pk).exists()
    can_vote = (
        settings.POLLS_WRITE_ENABLED
        and not has_voted
        and round_.is_open(timezone.now())
        and is_eligible_to_vote(account)
    )
    if can_vote and round_.ballot.kind == Ballot.Kind.CONTEST:
        can_vote = round_.options.exists()
    return {
        "hasVoted": has_voted,
        "canVote": can_vote,
    }


@sensitive_variables("account_id", "option_id")
def cast_vote(*, round_id, account_id, option_id):
    if not settings.POLLS_WRITE_ENABLED:
        raise PermissionDenied
    try:
        # The view is outside any transaction. A successful return follows commit.
        with transaction.atomic(durable=True):
            try:
                round_ = VotingRound.objects.select_related("ballot").select_for_update(of=("self",)).get(pk=round_id)
            except VotingRound.DoesNotExist as exc:
                raise Http404 from exc
            if not public_rounds().filter(pk=round_id).exists():
                raise Http404
            if not round_.is_open(timezone.now()):
                return VOTING_CLOSED
            account = get_user_model().objects.filter(pk=account_id).first()
            if not is_eligible_to_vote(account):
                return NOT_ELIGIBLE
            if not round_.options.filter(pk=option_id).exists():
                return INVALID_OPTION
            if round_.ballot.kind == Ballot.Kind.LOCAL and group_votes(
                round_.ballot.initiative_id,
            ).filter(account_id=account.pk).exists():
                return ALREADY_VOTED
            Vote.objects.create(round=round_, account_id=account_id, option_id=option_id)
            log_committed("vote.cast", user_id=account.pk, object_type="voting_round", object_id=round_.pk)
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        if constraint == "polls_vote_round_account_uniq":
            return ALREADY_VOTED
        raise
    return None


def count_votes(round_):
    return {
        str(row["option_id"]): row["count"]
        for row in round_.votes.values("option_id").annotate(count=Count("id"))
    }


def summarize(round_, counts):
    total = sum(counts.values())
    rows = []
    by_choice = {}
    options = round_.options.all()
    if round_.ballot.kind == Ballot.Kind.CONTEST:
        tie_break = round_.ballot.contest.tie_break
        tie_order = "candidate_id" if tie_break == ContestCycle.TieBreak.EARLIER else "-candidate_id"
        options = sorted(
            options.select_related("candidate").order_by(tie_order),
            key=lambda option: -counts.get(str(option.pk), 0),
        )
    for option in options:
        count = counts.get(str(option.pk), 0)
        by_choice[option.choice] = count
        share = Decimal(100 * count) / total if total else Decimal(0)
        rows.append({
            "label": option.label,
            "count": count,
            "percent": share.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP),
        })
    support = by_choice.get(VotingOption.Choice.SUPPORT, 0)
    oppose = by_choice.get(VotingOption.Choice.OPPOSE, 0)
    majority = ""
    if support != oppose:
        choice = VotingOption.Choice.SUPPORT if support > oppose else VotingOption.Choice.OPPOSE
        majority = choice.label
    return {"total": total, "rows": rows, "majority": majority}
