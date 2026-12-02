from django.conf import settings
from django.db.models import Case, Count, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from . import services
from .forms import VoteForm
from .models import Vote, VotingRound


def with_participant_counts(rounds):
    totals = Vote.objects.filter(round_id=OuterRef("pk")).values("round_id").annotate(total=Count("pk"))
    frozen = Q(state=VotingRound.State.RESULTS_PUBLISHED, published_counts__isnull=False) & ~Q(published_counts=None)
    return rounds.annotate(participant_count=Case(
        When(frozen, then=Value(0)),
        default=Coalesce(Subquery(totals.values("total")), 0),
    ))


def with_round_activity(rounds, user):
    return with_participant_counts(services.with_participation(rounds, user))


def results_context(round_):
    summary = None
    if round_.state == VotingRound.State.RESULTS_PUBLISHED and round_.published_counts is not None:
        summary = services.summarize(round_, round_.published_counts)
    return {
        "round_id": round_.pk,
        "participants": summary["total"] if summary is not None else round_.participant_count,
        "state": round_.effective_state(timezone.now()),
        "summary": summary,
    }


def round_context(round_, user, *, on_initiative=False):
    ballot = round_.ballot
    detail_url = reverse("polls:detail", args=[round_.pk])
    if on_initiative:
        detail_url = reverse("catalog:detail", args=[ballot.initiative_id]) + f"#round-{round_.pk}"
    return {
        **results_context(round_),
        "initiative_id": ballot.initiative_id,
        "question": ballot.question,
        "organizer_name": ballot.organizer_name,
        "purpose": round_.purpose,
        "results_use": round_.results_use,
        "starts_at": round_.starts_at,
        "ends_at": round_.ends_at,
        "rules_version": round_.rules_version,
        "is_demo": round_.review.is_demo,
        "write_enabled": settings.POLLS_WRITE_ENABLED,
        "participation": services.participation(round_, user),
        "form": VoteForm(options=round_.options.all(), auto_id=f"round-{round_.pk}-%s"),
        "detail_url": detail_url,
        "on_initiative": on_initiative,
        "authenticated": user.is_authenticated,
    }
