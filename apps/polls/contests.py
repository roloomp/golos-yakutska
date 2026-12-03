from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext

from apps.catalog.models import Initiative

from .models import Ballot, ContestCycle, ContestWinner, VotingOption, VotingRound
from .services import is_organizer
from .votes import count_votes

State = VotingRound.State


@transaction.atomic
def create_cycle(*, organizer, name, purpose, finalist_limit, tie_break, starts_at, cutoff, final_starts_at, ends_at):
    if not is_organizer(organizer):
        raise PermissionDenied
    if not (
        timezone.now() < starts_at < cutoff <= final_starts_at < ends_at
        and finalist_limit > 0 and tie_break in ContestCycle.TieBreak.values
    ):
        raise ValidationError(gettext("Проверьте расписание и правила конкурса."))
    ballot = Ballot.objects.create(
        kind=Ballot.Kind.CONTEST, organizer=organizer, organizer_name=organizer.public_name, question=name,
    )
    qualifying = VotingRound.objects.create(
        ballot=ballot, state=State.SCHEDULED, starts_at=starts_at, ends_at=cutoff, purpose=purpose,
        results_use=gettext("Определить участников финального тура."),
    )
    final = VotingRound.objects.create(
        ballot=ballot, starts_at=final_starts_at, ends_at=ends_at, purpose=purpose,
        results_use=gettext("Определить победителя конкурса."),
    )
    return ContestCycle.objects.create(
        ballot=ballot, qualifying_round=qualifying, final_round=final,
        finalist_limit=finalist_limit, tie_break=tie_break,
    )


def _locked_cycle(pk):
    return get_object_or_404(ContestCycle.objects.select_for_update().select_related("ballot"), pk=pk)


def _locked_round(pk):
    return VotingRound.objects.select_for_update().get(pk=pk)


def entry_snapshot(idea):
    return {
        "title": idea.title, "description": idea.description, "address": idea.address,
        "latitude": idea.latitude, "longitude": idea.longitude,
        "photo_id": idea.photos.filter(approved=True).order_by("pk").values_list("id", flat=True).first(),
    }


@transaction.atomic
def apply(*, cycle_id, initiative_id, author):
    cycle = _locked_cycle(cycle_id)
    if timezone.now() >= cycle.qualifying_round.starts_at:
        raise ValidationError(gettext("Приём заявок на этот конкурс завершён."))
    idea = get_object_or_404(
        Initiative.objects.select_for_update(), pk=initiative_id, author=author,
        status=Initiative.Status.PUBLISHED, kind=Initiative.Kind.CONTEST,
    )
    entry, _ = cycle.entries.get_or_create(initiative=idea, defaults=entry_snapshot(idea))
    return entry


@transaction.atomic
def admit(*, cycle_id, entry_id, organizer, approved):
    cycle = _locked_cycle(cycle_id)
    if not is_organizer(organizer) or cycle.ballot.organizer_id != organizer.pk:
        raise PermissionDenied
    first = _locked_round(cycle.qualifying_round_id)
    if timezone.now() >= first.starts_at:
        raise ValidationError(gettext("Список кандидатов закрыт."))
    entry = get_object_or_404(cycle.entries, pk=entry_id)
    entry.admitted = approved
    entry.save(update_fields=["admitted"])
    if approved:
        VotingOption.objects.get_or_create(round=first, candidate=entry, choice=VotingOption.Choice.PROJECT)
    else:
        first.options.filter(candidate=entry).delete()


def _freeze(round_, tie_break):
    counts = count_votes(round_)
    ordered = round_.options.order_by("candidate_id" if tie_break == ContestCycle.TieBreak.EARLIER else "-candidate_id")
    ranked = sorted(ordered, key=lambda option: -counts.get(str(option.pk), 0))
    round_.published_counts = counts
    round_.state = State.RESULTS_PUBLISHED
    round_.save(update_fields=["published_counts", "state"])
    return ranked


@transaction.atomic
def settle(cycle_id):
    cycle = _locked_cycle(cycle_id)
    if cycle.finished_at is not None:
        return
    first = _locked_round(cycle.qualifying_round_id)
    now = timezone.now()
    if now < first.ends_at:
        return
    final = _locked_round(cycle.final_round_id)
    if first.state != State.RESULTS_PUBLISHED:
        qualified = _freeze(first, cycle.tie_break)[:cycle.finalist_limit]
        VotingOption.objects.bulk_create([
            VotingOption(round=final, candidate_id=option.candidate_id, choice=VotingOption.Choice.PROJECT)
            for option in qualified
        ])
        if qualified:
            final.state = State.SCHEDULED
            final.save(update_fields=["state"])
        else:
            _freeze(final, cycle.tie_break)
            cycle.finished_at = first.ends_at
            cycle.save(update_fields=["finished_at"])
            return
    if now >= final.ends_at and final.state != State.RESULTS_PUBLISHED:
        ranked = _freeze(final, cycle.tie_break)
        if ranked and (votes := final.published_counts.get(str(ranked[0].pk), 0)):
            ContestWinner.objects.create(cycle=cycle, entry_id=ranked[0].candidate_id, votes=votes)
        cycle.finished_at = final.ends_at
        cycle.save(update_fields=["finished_at"])


def settle_due():
    now = timezone.now()
    due = ContestCycle.objects.filter(finished_at__isnull=True, qualifying_round__ends_at__lte=now).filter(
        ~Q(qualifying_round__state=State.RESULTS_PUBLISHED) | Q(final_round__ends_at__lte=now),
    ).values_list("pk", flat=True)
    for pk in due.iterator():
        settle(pk)
