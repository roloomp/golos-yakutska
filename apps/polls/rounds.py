from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from apps.catalog.models import Initiative
from apps.catalog.services import locked_initiative
from apps.decisions.services import ensure_demo_review
from config.audit import log_committed

from .models import Ballot, VotingOption, VotingRound
from .notifications import schedule_round_notifications
from .services import is_organizer, owns_ballot
from .votes import count_votes

INVALID_TRANSITION = "INVALID_TRANSITION"
State = VotingRound.State
LEGACY_CHOICES = (VotingOption.Choice.SUPPORT, VotingOption.Choice.OPPOSE, VotingOption.Choice.ABSTAIN)


@transaction.atomic
def create_draft(
    *, organizer, initiative, organizer_name, question, demo_review, purpose, results_use,
    starts_at, ends_at,
):
    if not is_organizer(organizer) or not demo_review:
        raise PermissionDenied
    initiative = locked_initiative(initiative.pk)
    if initiative.status != Initiative.Status.PUBLISHED or initiative.kind:
        raise Http404
    review = ensure_demo_review(initiative, organizer)
    ballot = Ballot.objects.create(
        initiative=initiative, organizer=organizer, organizer_name=organizer_name, question=question
    )
    round_ = VotingRound.objects.create(
        ballot=ballot, review=review, purpose=purpose, results_use=results_use,
        starts_at=starts_at, ends_at=ends_at,
    )
    VotingOption.objects.bulk_create(
        VotingOption(round=round_, choice=choice) for choice in LEGACY_CHOICES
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
    if not owns_ballot(round_, organizer) or round_.ballot.kind != Ballot.Kind.LEGACY:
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
    initiative = locked_initiative(round_.ballot.initiative_id)
    now = timezone.now()
    if action == "schedule" and round_.state == State.DRAFT:
        if (
            initiative.status != Initiative.Status.PUBLISHED
            or round_.review.initiative_id != initiative.pk
            or round_.review.reviewer_id != organizer.pk
            or not round_.review.is_demo
            or round_.starts_at < now
            or set(round_.options.values_list("choice", flat=True)) != set(LEGACY_CHOICES)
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


def available_action(round_, now):
    state = round_.state
    if state == State.DRAFT:
        return "schedule"
    if state in (State.SCHEDULED, State.OPEN) and state != round_.effective_state(now):
        return "sync"
    if state == State.CLOSED:
        return "publish"
    return None
