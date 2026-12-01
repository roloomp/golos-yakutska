from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.services import NOT_ELIGIBLE
from apps.catalog.forms import TerritoryFilter

from . import services
from .forms import DraftForm, RulesForm, VoteForm
from .models import VotingRound
from .presentation import results_context, round_context

State = VotingRound.State
VOTE_ERRORS = {
    services.ALREADY_VOTED: (409, "Вы уже голосовали"),
    services.VOTING_CLOSED: (409, "Голосование завершено"),
    NOT_ELIGIBLE: (403, "Подключите Госуслуги в профиле, чтобы голосовать"),
    services.INVALID_OPTION: (400, "Недействительный вариант."),
}


@never_cache
@require_GET
def index(request):
    rounds = services.public_rounds().select_related("ballot").order_by("-starts_at", "-pk")
    form = TerritoryFilter(request)
    rounds = form.apply(rounds, "ballot__initiative__").values(
        "id", "ballot__question", "ballot__initiative__territory__name", "ends_at",
    )
    page = Paginator(rounds, 20).get_page(request.GET.get("page"))
    return render(request, "polls/index.html", {
        "rounds": page, "form": form,
        "can_organize": services.is_organizer(request.user),
    })


def _public_round(pk):
    return get_object_or_404(
        services.public_rounds().select_related("ballot__initiative", "review"), pk=pk
    )


def _detail(request, round_, *, code=None):
    initiative = round_.ballot.initiative
    return render(request, "polls/detail.html", {
        "round": round_context(round_, request.user),
        "initiative_title": initiative.title,
        "initiative_description": initiative.description,
        "vote_code": code,
        "vote_error": VOTE_ERRORS[code][1] if code else "",
    }, status=VOTE_ERRORS[code][0] if code else 200)


@never_cache
@require_GET
def detail(request, pk):
    return _detail(request, _public_round(pk))


@never_cache
@require_GET
def status(request, pk):
    return JsonResponse(services.participation(_public_round(pk), request.user))


@never_cache
@require_GET
def results(request, pk):
    round_ = get_object_or_404(services.public_rounds().prefetch_related("options"), pk=pk)
    return render(request, "polls/_live_results.html", {"round": results_context(round_)})


@never_cache
@sensitive_post_parameters()
@require_POST
def vote(request, pk):
    round_ = _public_round(pk)
    return_url = reverse("polls:detail", args=[pk])
    if request.POST.get("return_to") == "initiative":
        return_url = reverse("catalog:detail", args=[round_.ballot.initiative_id]) + f"#round-{pk}"
    if not request.user.is_authenticated:
        return redirect_to_login(return_url)
    if not settings.POLLS_WRITE_ENABLED:
        raise PermissionDenied
    form = VoteForm(request.POST, options=round_.options.all())
    code = services.cast_vote(
        round_id=pk,
        account_id=request.user.pk,
        option_id=form.cleaned_data["option"] if form.is_valid() else None,
    )
    if request.headers.get("Accept") == "application/json":
        if code:
            return JsonResponse({"code": code, "message": VOTE_ERRORS[code][1]}, status=VOTE_ERRORS[code][0])
        messages.success(request, "Ваш голос учтён")
        return JsonResponse({"saved": True})
    if code:
        return _detail(request, _public_round(pk), code=code)
    messages.success(request, "Ваш голос учтён")
    return redirect(return_url)


@login_required
@require_http_methods(["GET", "POST"])
def organize(request):
    if not services.is_organizer(request.user):
        raise PermissionDenied
    form = DraftForm(
        request.POST if request.method == "POST" else None,
        initial={"initiative": request.GET.get("initiative")},
    )
    if request.method == "POST" and form.is_valid():
        round_ = services.create_draft(organizer=request.user, **form.cleaned_data)
        return redirect("polls:manage", pk=round_.pk)
    rounds = VotingRound.objects.filter(ballot__organizer=request.user).select_related("ballot")
    return render(request, "polls/organize.html", {
        "form": form,
        "rounds": [{"id": round_.pk, "question": round_.ballot.question} for round_ in rounds.order_by("-pk")],
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def manage(request, pk):
    round_ = get_object_or_404(VotingRound.objects.select_related("ballot"), pk=pk)
    if not services.owns_ballot(round_, request.user):
        raise PermissionDenied
    state = round_.state
    action = None
    summary = None
    form = None
    if state == State.DRAFT:
        action = "schedule"
        form = RulesForm(
            request.POST if request.method == "POST" else None,
            initial={
                "organizer_name": round_.ballot.organizer_name,
                "question": round_.ballot.question,
                "purpose": round_.purpose,
                "results_use": round_.results_use,
                "starts_at": round_.starts_at,
                "ends_at": round_.ends_at,
            },
        )
        if request.method == "POST" and form.is_valid():
            code = services.update_draft(round_id=pk, organizer=request.user, **form.cleaned_data)
            if code:
                return JsonResponse({"code": code}, status=409)
            return redirect("polls:manage", pk=pk)
    elif request.method == "POST":
        return JsonResponse({"code": services.INVALID_TRANSITION}, status=409)
    elif state in (State.SCHEDULED, State.OPEN) and state != round_.effective_state(timezone.now()):
        action = "sync"
    elif state == State.CLOSED:
        action = "publish"
        summary = services.summarize(round_, services.count_votes(round_))
    return render(request, "polls/manage.html", {
        "round_id": round_.pk,
        "question": round_.ballot.question,
        "state": state,
        "state_label": round_.get_state_display(),
        "starts_at": round_.starts_at,
        "ends_at": round_.ends_at,
        "form": form,
        "action": action,
        "summary": summary,
    })


@require_POST
@login_required
def transition(request, pk):
    code = services.transition(
        round_id=pk, organizer=request.user, action=request.POST.get("action")
    )
    if code:
        messages.error(request, "Переход недоступен для этого тура. Проверьте статус инициативы и сроки.")
    return redirect("polls:manage", pk=pk)
