from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Value
from django.http import Http404
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from apps.accounts.models import Role
from apps.accounts.notifications import schedule_round_notifications
from apps.accounts.services import NOT_ELIGIBLE, is_eligible_to_vote
from apps.catalog.models import Initiative
from apps.decisions.models import Review
from config.audit import log_committed

from .models import Ballot, Vote, VotingOption, VotingRound

ALREADY_VOTED = "ALREADY_VOTED"
VOTING_CLOSED = "VOTING_CLOSED"
INVALID_OPTION = "INVALID_OPTION"
INVALID_TRANSITION = "INVALID_TRANSITION"
State = VotingRound.State


def public_rounds():
    return VotingRound.objects.filter(
        ballot__initiative__status=Initiative.Status.PUBLISHED,
    ).exclude(state=State.DRAFT)


def is_organizer(account):
    return (
        settings.POLLS_WRITE_ENABLED
        and account.is_authenticated
        and account.is_active
        and account.role == Role.ORGANIZER
    )


def owns_ballot(round_, account):
    return is_organizer(account) and round_.ballot.organizer_id == account.pk


def with_participation(rounds, account):
    has_voted = Value(False)
    if account.is_authenticated:
        has_voted = Exists(Vote.objects.filter(round_id=OuterRef("pk"), account_id=account.pk))
    return rounds.annotate(viewer_has_voted=has_voted)


def participation(round_, account):
    has_voted = round_.viewer_has_voted
    can_vote = (
        settings.POLLS_WRITE_ENABLED
        and not has_voted
        and round_.is_open(timezone.now())
        and is_eligible_to_vote(account)
    )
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
                round_ = VotingRound.objects.select_for_update().get(pk=round_id)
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
            Vote.objects.create(round=round_, account_id=account_id, option_id=option_id)
            log_committed("vote.cast", user_id=account.pk, object_type="voting_round", object_id=round_.pk)
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        if constraint == "polls_vote_round_account_uniq":
            return ALREADY_VOTED
        raise
    return None


@transaction.atomic
def create_draft(
    *, organizer, initiative, organizer_name, question, demo_review, purpose, results_use,
    starts_at, ends_at,
):
    if not is_organizer(organizer) or not demo_review:
        raise PermissionDenied
    try:
        initiative = Initiative.objects.select_for_update().get(pk=initiative.pk)
    except Initiative.DoesNotExist as exc:
        raise Http404 from exc
    if initiative.status != Initiative.Status.PUBLISHED:
        raise Http404
    review, _ = Review.objects.get_or_create(
        initiative=initiative, reviewer=organizer, is_demo=True
    )
    ballot = Ballot.objects.create(
        initiative=initiative, organizer=organizer, organizer_name=organizer_name, question=question
    )
    round_ = VotingRound.objects.create(
        ballot=ballot, review=review, purpose=purpose, results_use=results_use,
        starts_at=starts_at, ends_at=ends_at,
    )
    VotingOption.objects.bulk_create(
        VotingOption(round=round_, choice=choice) for choice in VotingOption.Choice.values
    )
    log_committed(
        "voting_round.created", user_id=organizer.pk, object_type="voting_round", object_id=round_.pk,
        status=round_.state,
    )
    return round_


def _lock_owned_round(round_id, organizer):
    try:
        # Favorite changes hold the initiative lock while inserting references to scheduled rounds.
        round_ = VotingRound.objects.select_related("ballot", "review").select_for_update(
            of=("self", "ballot"), no_key=True,
        ).get(pk=round_id)
    except VotingRound.DoesNotExist as exc:
        raise Http404 from exc
    if not owns_ballot(round_, organizer):
        raise PermissionDenied
    return round_


@transaction.atomic
def update_draft(
    *, round_id, organizer, organizer_name, question, purpose, results_use, starts_at, ends_at,
):
    round_ = _lock_owned_round(round_id, organizer)
    if round_.state != State.DRAFT:
        return INVALID_TRANSITION
    ballot = round_.ballot
    if (ballot.organizer_name, ballot.question) != (organizer_name, question):
        if ballot.rounds.exclude(state=State.DRAFT).exists():
            return INVALID_TRANSITION
        ballot.organizer_name = organizer_name
        ballot.question = question
        ballot.save(update_fields=["organizer_name", "question"])
    round_.purpose = purpose
    round_.results_use = results_use
    round_.starts_at = starts_at
    round_.ends_at = ends_at
    round_.save(update_fields=["purpose", "results_use", "starts_at", "ends_at"])
    return None


@transaction.atomic
def transition(*, round_id, organizer, action):
    round_ = _lock_owned_round(round_id, organizer)
    previous_status = round_.state
    initiative = Initiative.objects.select_for_update().get(pk=round_.ballot.initiative_id)
    now = timezone.now()
    if action == "schedule" and round_.state == State.DRAFT:
        if (
            initiative.status != Initiative.Status.PUBLISHED
            or round_.review.initiative_id != initiative.pk
            or round_.review.reviewer_id != organizer.pk
            or not round_.review.is_demo
            or round_.starts_at < now
            or set(round_.options.values_list("choice", flat=True)) != set(VotingOption.Choice.values)
        ):
            return INVALID_TRANSITION
        round_.state = State.SCHEDULED
    elif action == "sync" and round_.state in (State.SCHEDULED, State.OPEN):
        next_state = round_.effective_state(now)
        if initiative.status != Initiative.Status.PUBLISHED or next_state == round_.state:
            return INVALID_TRANSITION
        round_.state = next_state
    elif action == "publish" and round_.state == State.CLOSED:
        if initiative.status != Initiative.Status.PUBLISHED or now < round_.ends_at:
            return INVALID_TRANSITION
        round_.published_counts = count_votes(round_)
        round_.state = State.RESULTS_PUBLISHED
    else:
        return INVALID_TRANSITION
    round_.save(update_fields=["state", "published_counts"])
    if action == "schedule":
        schedule_round_notifications(round_, initiative)
    log_committed(
        "voting_round.status_changed", user_id=organizer.pk, object_type="voting_round", object_id=round_.pk,
        previous_status=previous_status, status=round_.state,
    )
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
    for option in round_.options.all():
        count = counts.get(str(option.pk), 0)
        by_choice[option.choice] = count
        share = Decimal(100 * count) / total if total else Decimal(0)
        rows.append({
            "label": option.get_choice_display(),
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
