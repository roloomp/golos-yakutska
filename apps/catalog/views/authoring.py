from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from .. import assistant, services
from ..forms import InitiativeForm
from ..models import Category, Initiative

Status = Initiative.Status


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def create(request):
    if not services.can_write(request.user):
        raise PermissionDenied
    form = InitiativeForm(request.POST, request.FILES) if request.method == "POST" else InitiativeForm()
    if request.method == "POST" and form.is_valid():
        initiative = form.save(commit=False)
        initiative.author = request.user
        with transaction.atomic():
            submitted, error = services.save_initiative(
                form, initiative, request.user, submit_now=request.POST.get("action") == "submit",
            )
            _submit_message(request, submitted, error)
        return redirect("catalog:detail", pk=initiative.pk)
    return render(request, "catalog/form.html", {
        "form": form, "heading": "Новая инициатива", "ai_backend": settings.AI_BACKEND,
    })


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def suggestion(request):
    if not services.can_write(request.user) or settings.AI_BACKEND == "off":
        raise PermissionDenied
    fields = InitiativeForm.Meta.fields
    initial = {key: request.POST.get(key, "") for key in fields}
    initial["citywide"] = "citywide" in request.POST
    advice = ""
    message = ""
    try:
        category = Category.objects.get(pk=initial["category"])
    except (Category.DoesNotExist, ValueError):
        message = "Выберите категорию для подсказки."
    else:
        if settings.AI_BACKEND == "local" and not initial["description"].strip():
            message = "Опишите проблему своими словами, чтобы получить подсказку."
        else:
            try:
                advice = assistant.suggest(
                    category, title=initial["title"], description=initial["description"], solution=initial["solution"],
                )
            except assistant.SuggestionUnavailable:
                message = "Подсказка недоступна. Можно продолжить вручную."
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"advice": advice, "message": message} if message else {"advice": advice})
    if message:
        messages.info(request, message)
    return render(request, "catalog/form.html", {
        "form": InitiativeForm(initial=initial), "heading": "Новая инициатива",
        "ai_backend": settings.AI_BACKEND, "advice": advice,
    })


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def edit(request, pk):
    if not services.can_write(request.user):
        raise PermissionDenied
    if request.method == "GET":
        return _edit(request, get_object_or_404(Initiative, pk=pk))
    with transaction.atomic():
        return _edit(request, services.locked_initiative(pk))


def _submit_message(request, submitted, error):
    if error:
        messages.error(request, error)
    elif submitted:
        messages.success(request, "Идея отправлена на модерацию. Статус можно проверить в личном кабинете.")


def _edit(request, initiative):
    services.require_author(initiative, request.user)
    if initiative.status not in services.EDITABLE:
        raise PermissionDenied
    form_data = (request.POST, request.FILES) if request.method == "POST" else ()
    form = InitiativeForm(*form_data, instance=initiative)
    if request.method == "POST" and form.is_valid():
        submitted, error = services.save_initiative(
            form, form.save(commit=False), request.user, submit_now=request.POST.get("action") == "submit",
        )
        _submit_message(request, submitted, error)
        return redirect("catalog:detail", pk=initiative.pk)
    return render(request, "catalog/form.html", {
        "form": form, "heading": "Исправить идею", "initiative_id": initiative.pk,
        "needs_revision": initiative.status == Status.NEEDS_REVISION,
    })


@login_required
@require_POST
def submit(request, pk):
    error = services.submit(pk, request.user)
    if error:
        messages.error(request, error)
    else:
        messages.success(request, "Идея отправлена на модерацию. Она пока не видна в каталоге")
    return redirect("catalog:detail", pk=pk)
