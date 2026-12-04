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
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.catalog.feed import DEMO_PHOTOS
from apps.catalog.filters import TerritoryFilter
from config.errors import error_response

from . import contests, services
from . import rounds as round_service
from . import votes as vote_service
from .forms import DraftForm, RulesForm, VoteForm
from .models import Ballot, VotingRound
from .presentation import results_context, round_context, with_participant_counts, with_round_activity

State = VotingRound.State
RULES_CONFLICT = _("Правила этого тура уже нельзя изменить. Обновите страницу, чтобы увидеть его состояние.")


@never_cache
@require_GET
def index(request):
    rounds = services.public_rounds().exclude(ballot__kind=Ballot.Kind.LOCAL).order_by("-starts_at", "-pk")
    form = TerritoryFilter(request)
    rounds = form.apply(rounds, "ballot__initiative__").values(
        "id", "ballot__question", "ballot__initiative__territory__name", "ends_at",
    )
    page = Paginator(rounds, 20).get_page(request.GET.get("page"))
    return render(request, "polls/index.html", {
        "rounds": page, "form": form,
        "can_organize": services.is_organizer(request.user),
    })


def _detail(request, pk, *, code=None):
    rounds = with_round_activity(services.public_rounds(), request.user).select_related("ballot__initiative", "review")
    round_ = get_object_or_404(rounds, pk=pk)
    contest_id = None
    if round_.ballot.kind == Ballot.Kind.CONTEST:
        contest_id = round_.ballot.contest.pk
        if round_.state != State.RESULTS_PUBLISHED and round_.ends_at <= timezone.now():
            contests.settle(contest_id)
            round_ = get_object_or_404(rounds, pk=pk)
    initiative = round_.ballot.initiative
    return render(request, "polls/detail.html", {
        "round": round_context(round_, request.user),
        "demo_photo": DEMO_PHOTOS.get(initiative.demo_slug) if initiative else None,
        "initiative_title": initiative.title if initiative else round_.ballot.question,
        "initiative_description": initiative.description if initiative else "",
        "contest_id": contest_id,
        "vote_code": code,
        "vote_error": vote_service.VOTE_ERRORS[code][1] if code else "",
    }, status=vote_service.VOTE_ERRORS[code][0] if code else 200)


@never_cache
@require_GET
def detail(request, pk):
    return _detail(request, pk)


@never_cache
@require_GET
def status(request, pk):
    rounds = services.public_rounds().select_related("ballot").only(
        "state", "starts_at", "ends_at", "ballot__kind", "ballot__initiative_id",
    )
    round_ = get_object_or_404(vote_service.with_participation(rounds, request.user), pk=pk)
    return JsonResponse(vote_service.participation(round_, request.user))


@never_cache
@require_GET
def results(request, pk):
    rounds = with_participant_counts(services.public_rounds()).select_related("ballot")
    round_ = get_object_or_404(rounds, pk=pk)
    if round_.ballot.kind == Ballot.Kind.CONTEST and round_.state != State.RESULTS_PUBLISHED:
        if round_.ends_at <= timezone.now():
            contests.settle(round_.ballot.contest.pk)
            round_ = get_object_or_404(rounds, pk=pk)
    return render(request, "polls/_live_results.html", {"round": results_context(round_)})


@never_cache
@sensitive_post_parameters()
@require_POST
def vote(request, pk):
    rounds = services.public_rounds().select_related("ballot").only("ballot__initiative_id")
    round_ = get_object_or_404(rounds, pk=pk)
    return_url = reverse("polls:detail", args=[pk])
    if request.POST.get("return_to") == "initiative" and round_.ballot.initiative_id is not None:
        return_url = reverse("catalog:detail", args=[round_.ballot.initiative_id]) + f"#round-{pk}"
    if not request.user.is_authenticated:
        return redirect_to_login(return_url)
    if not settings.POLLS_WRITE_ENABLED:
        raise PermissionDenied
    form = VoteForm(request.POST, options=round_.options.select_related("candidate"))
    code = vote_service.cast_vote(
        round_id=pk,
        account_id=request.user.pk,
        option_id=form.cleaned_data["option"] if form.is_valid() else None,
    )
    if request.headers.get("Accept") == "application/json":
        if code:
            return JsonResponse(
                {"code": code, "message": vote_service.VOTE_ERRORS[code][1]},
                status=vote_service.VOTE_ERRORS[code][0],
            )
        messages.success(request, gettext("Ваш голос учтён"))
        return JsonResponse({"saved": True})
    if code:
        return _detail(request, pk, code=code)
    messages.success(request, gettext("Ваш голос учтён"))
    return redirect(return_url)


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def organize(request):
    if not services.is_organizer(request.user):
        raise PermissionDenied
    form = DraftForm(
        request.POST if request.method == "POST" else None,
        initial={"initiative": request.GET.get("initiative")},
    )
    if request.method == "POST" and form.is_valid():
        round_ = round_service.create_draft(organizer=request.user, **form.cleaned_data)
        return redirect("polls:manage", pk=round_.pk)
    rounds = VotingRound.objects.filter(
        ballot__organizer=request.user, ballot__kind=Ballot.Kind.LEGACY,
    ).order_by("-pk").values_list("pk", "ballot__question")
    return render(request, "polls/organize.html", {
        "form": form,
        "rounds": [{"id": pk, "question": question} for pk, question in rounds],
    })


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def manage(request, pk):
    round_ = get_object_or_404(VotingRound.objects.select_related("ballot"), pk=pk)
    if not services.owns_ballot(round_, request.user) or round_.ballot.kind != Ballot.Kind.LEGACY:
        raise PermissionDenied
    state = round_.state
    summary = None
    form = None
    if state == State.DRAFT:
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
            code = round_service.update_draft(round_id=pk, organizer=request.user, **form.cleaned_data)
            if code:
                return error_response(request, 409, code=code, message=RULES_CONFLICT)
            return redirect("polls:manage", pk=pk)
    elif request.method == "POST":
        return error_response(request, 409, code=round_service.INVALID_TRANSITION, message=RULES_CONFLICT)
    action = round_service.available_action(round_, timezone.now())
    if action == "publish":
        summary = vote_service.summarize(round_, vote_service.count_votes(round_))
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
    code = round_service.transition(
        round_id=pk, organizer=request.user, action=request.POST.get("action")
    )
    if code:
        messages.error(request, gettext("Переход недоступен для этого тура. Проверьте статус инициативы и сроки."))
    return redirect("polls:manage", pk=pk)
