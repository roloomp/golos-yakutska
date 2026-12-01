from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from . import services
from .forms import VoteForm
from .models import VotingRound


def round_context(round_, user, *, on_initiative=False):
    ballot = round_.ballot
    summary = None
    if round_.state == VotingRound.State.RESULTS_PUBLISHED:
        summary = services.summarize(round_, round_.published_counts)
    detail_url = reverse("polls:detail", args=[round_.pk])
    if on_initiative:
        detail_url = reverse("catalog:detail", args=[ballot.initiative_id]) + f"#round-{round_.pk}"
    return {
        "round_id": round_.pk,
        "initiative_id": ballot.initiative_id,
        "question": ballot.question,
        "organizer_name": ballot.organizer_name,
        "purpose": round_.purpose,
        "results_use": round_.results_use,
        "starts_at": round_.starts_at,
        "ends_at": round_.ends_at,
        "rules_version": round_.rules_version,
        "participants": round_.votes.count(),
        "state": round_.effective_state(timezone.now()),
        "is_demo": round_.review.is_demo,
        "write_enabled": settings.POLLS_WRITE_ENABLED,
        "participation": services.participation(round_, user),
        "form": VoteForm(options=round_.options.all(), auto_id=f"round-{round_.pk}-%s"),
        "summary": summary,
        "detail_url": detail_url,
        "on_initiative": on_initiative,
        "authenticated": user.is_authenticated,
    }
