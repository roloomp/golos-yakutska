from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.catalog.models import Initiative
from apps.catalog.services import can_moderate, can_write
from config.audit import log_event

from . import contests
from .forms import ContestForm
from .models import ContestCycle, ContestWinner, VotingRound
from .services import is_organizer

State = VotingRound.State


@require_GET
@never_cache
def index(request):
    contests.settle_due()
    cycles = ContestCycle.objects.select_related("ballot", "qualifying_round", "final_round").order_by("-pk")
    return render(request, "polls/contests.html", {"cycles": cycles, "can_create": is_organizer(request.user)})


@login_required
@require_http_methods(["GET", "POST"])
@sensitive_post_parameters()
@never_cache
def create(request):
    if not is_organizer(request.user):
        raise PermissionDenied
    form = ContestForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            cycle = contests.create_cycle(organizer=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("polls:contest", pk=cycle.pk)
    return render(request, "polls/contest_form.html", {"form": form})


@require_GET
@never_cache
def detail(request, pk):
    contests.settle(pk)
    cycle = get_object_or_404(
        ContestCycle.objects.select_related("ballot", "qualifying_round", "final_round", "winner"), pk=pk,
    )
    accepting = timezone.now() < cycle.qualifying_round.starts_at
    manages = is_organizer(request.user) and cycle.ballot.organizer_id == request.user.pk
    eligible = ()
    if accepting and can_write(request.user):
        eligible = Initiative.objects.filter(
            author=request.user, status=Initiative.Status.PUBLISHED, kind=Initiative.Kind.CONTEST,
        ).exclude(contest_entries__cycle=cycle).order_by("title", "pk").values("id", "title")
    entries = cycle.entries.order_by("pk")
    if not manages:
        visible = Q(admitted=True)
        if request.user.is_authenticated:
            visible |= Q(initiative__author=request.user)
        entries = entries.filter(visible)
    finalists = set(cycle.final_round.options.values_list("candidate_id", flat=True))
    rows = [{
        "id": entry.pk, "title": entry.title, "initiative_id": entry.initiative_id, "admitted": entry.admitted,
        "finalist": entry.pk in finalists,
    } for entry in entries]
    return render(request, "polls/contest.html", {
        "cycle": cycle, "entries": rows, "eligible": eligible, "accepting": accepting, "manages": manages,
        "qualifying_finished": cycle.qualifying_round.state == State.RESULTS_PUBLISHED,
        "final_available": cycle.final_round.state != State.DRAFT,
    })


@login_required
@require_POST
@sensitive_post_parameters()
def apply(request, pk, initiative_id):
    if not can_write(request.user):
        raise PermissionDenied
    try:
        contests.apply(cycle_id=pk, initiative_id=initiative_id, author=request.user)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, gettext("Заявка подана на конкурс."))
    return redirect("polls:contest", pk=pk)


@login_required
@require_POST
@sensitive_post_parameters()
def admit(request, pk, entry_id):
    action = request.POST.get("action")
    if action not in ("admit", "withdraw"):
        raise PermissionDenied
    try:
        contests.admit(cycle_id=pk, entry_id=entry_id, organizer=request.user, approved=action == "admit")
    except ValidationError as error:
        messages.error(request, error.messages[0])
    return redirect("polls:contest", pk=pk)


def _can_update(winner, account):
    return can_moderate(account) or (is_organizer(account) and winner.cycle.ballot.organizer_id == account.pk)


@require_GET
@never_cache
def winners(request):
    contests.settle_due()
    records = ContestWinner.objects.select_related("cycle__ballot", "entry").order_by("-cycle__finished_at", "-pk")
    return render(request, "polls/winners.html", {
        "winners": [{
            "id": winner.pk, "entry": winner.entry, "votes": winner.votes,
            "competition": winner.cycle.ballot.question, "cycle_id": winner.cycle_id,
            "finished_at": winner.cycle.finished_at, "status": winner.status,
            "status_label": winner.get_status_display(), "can_update": _can_update(winner, request.user),
        } for winner in records],
        "statuses": ContestWinner.Status.choices,
    })


@login_required
@require_POST
@sensitive_post_parameters()
def update_winner(request, pk):
    winner = get_object_or_404(ContestWinner.objects.select_related("cycle__ballot"), pk=pk)
    if not _can_update(winner, request.user) or request.POST.get("status") not in ContestWinner.Status.values:
        raise PermissionDenied
    ContestWinner.objects.filter(pk=pk).update(status=request.POST["status"])
    log_event("contest.implementation_changed", user_id=request.user.pk, object_type="contest_winner", object_id=pk)
    return redirect("polls:winners")
