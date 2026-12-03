from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.catalog.models import Initiative
from apps.polls.services import is_organizer

from .forms import ResponseForm, SurveyForm
from .models import Survey, SurveyResponse


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def create(request, initiative_id):
    if not is_organizer(request.user):
        raise PermissionDenied
    initiative = get_object_or_404(Initiative, pk=initiative_id, status=Initiative.Status.PUBLISHED)
    form = SurveyForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        survey = form.save(commit=False)
        survey.initiative, survey.organizer = initiative, request.user
        survey.save()
        return redirect("surveys:detail", pk=survey.pk)
    return render(request, "surveys/create.html", {
        "title": initiative.title, "question": Survey.question, "form": form,
    })


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def detail(request, pk):
    surveys = Survey.objects.filter(initiative__status=Initiative.Status.PUBLISHED)
    form = ResponseForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect_to_login(request.path)
        if not settings.POLLS_WRITE_ENABLED:
            raise PermissionDenied
        with transaction.atomic():
            survey = get_object_or_404(surveys.select_for_update(of=("self",)), pk=pk)
            if not survey.starts_at <= timezone.now() < survey.ends_at:
                messages.error(request, gettext("Приём ответов закрыт."))
                return redirect("surveys:detail", pk=pk)
            if form.is_valid():
                _, created = SurveyResponse.objects.get_or_create(
                    survey=survey, account=request.user, defaults={"answer": form.cleaned_data["answer"]},
                )
                messages.success(request, gettext("Ответ сохранён. Он не считается голосом") if created
                                 else gettext("Ваш ответ уже сохранён."))
                return redirect("surveys:detail", pk=pk)
    else:
        survey = get_object_or_404(surveys, pk=pk)
    now = timezone.now()
    summary = None
    if now >= survey.ends_at and is_organizer(request.user) and survey.organizer_id == request.user.pk:
        counts = dict(survey.responses.values_list("answer").annotate(total=Count("pk")))
        summary = [(label, counts.get(value, 0)) for value, label in SurveyResponse.Answer.choices]
    return render(request, "surveys/detail.html", {
        "question": survey.question, "purpose": survey.purpose, "results_use": survey.results_use,
        "organizer": survey.organizer_name, "initiative_id": survey.initiative_id,
        "start": survey.starts_at, "end": survey.ends_at, "future": now < survey.starts_at,
        "closed": now >= survey.ends_at, "summary": summary, "form": form,
        "write": settings.POLLS_WRITE_ENABLED,
        "answered": request.user.is_authenticated and survey.responses.filter(account=request.user).exists(),
    }, status=400 if form.is_bound else 200)
