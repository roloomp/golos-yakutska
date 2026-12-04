from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .. import assistant, geocoding, local_addresses, services
from ..forms import InitiativeForm
from ..models import Category, Initiative

Status = Initiative.Status


def _map_context():
    return {
        "yandex_tiles_api_key": settings.YANDEX_TILES_API_KEY,
        "map_enabled": bool(settings.YANDEX_TILES_API_KEY or settings.MAP_LOCAL_FALLBACK),
        "map_local_fallback": settings.MAP_LOCAL_FALLBACK,
        "address_search_enabled": bool(settings.YANDEX_TILES_API_KEY and settings.YANDEX_GEOCODER_API_KEY
                                       or settings.MAP_LOCAL_FALLBACK),
    }


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def geocode(request):
    if not services.can_write(request.user) or not _map_context()["address_search_enabled"]:
        raise PermissionDenied
    address = request.POST.get("address", "").strip()
    reverse = "latitude" in request.POST or "longitude" in request.POST
    if reverse:
        try:
            lat, lon = float(request.POST["latitude"]), float(request.POST["longitude"])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError
        except (KeyError, ValueError, OverflowError):
            return JsonResponse({"message": gettext("Проверьте координаты точки.")}, status=400)
    elif not address or len(address) > Initiative._meta.get_field("address").max_length:
        return JsonResponse({"message": gettext("Введите адрес объекта.")}, status=400)
    try:
        if settings.YANDEX_TILES_API_KEY and settings.YANDEX_GEOCODER_API_KEY:
            match = geocoding.reverse_address(lat, lon) if reverse else geocoding.find_address(address)
        else:
            match = local_addresses.nearest_address(lat, lon) if reverse else local_addresses.find_address(address)
    except geocoding.GeocoderAccessDenied:
        return JsonResponse({
            "message": gettext("Яндекс не принял ключ Геокодера. Выберите точку на карте вручную."),
        }, status=503)
    except geocoding.GeocoderUnavailable:
        return JsonResponse({"message": gettext("Поиск адреса недоступен. Выберите точку на карте.")}, status=503)
    if match is None:
        return JsonResponse({
            "message": gettext("Точный адрес не найден. Уточните населённый пункт и номер дома или выберите точку."),
        }, status=404)
    return JsonResponse(match)


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def create(request):
    if not services.can_write(request.user):
        raise PermissionDenied
    if request.method == "POST":
        form = InitiativeForm(request.POST, request.FILES)
    else:
        kind = request.GET.get("kind")
        form = InitiativeForm(initial={"kind": kind} if kind in Initiative.Kind.values else None)
    if request.method == "POST" and form.is_valid():
        initiative = form.save(commit=False)
        initiative.author = request.user
        with transaction.atomic():
            return _save(request, form, initiative)
    return render(request, "catalog/form.html", {
        "form": form, "heading": gettext("Новая инициатива"), "ai_backend": settings.AI_BACKEND,
        **_map_context(),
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
        message = gettext("Выберите категорию для подсказки.")
    else:
        if settings.AI_BACKEND == "local" and not initial["description"].strip():
            message = gettext("Опишите проблему своими словами, чтобы получить подсказку.")
        else:
            try:
                advice = assistant.suggest(
                    category, title=initial["title"], description=initial["description"], solution=initial["solution"],
                )
            except assistant.SuggestionUnavailable:
                message = gettext("Подсказка недоступна. Можно продолжить вручную.")
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"advice": advice, "message": message} if message else {"advice": advice})
    if message:
        messages.info(request, message)
    return render(request, "catalog/form.html", {
        "form": InitiativeForm(initial=initial), "heading": gettext("Новая инициатива"),
        "ai_backend": settings.AI_BACKEND, "advice": advice,
        **_map_context(),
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


def _save(request, form, initiative):
    services.save_initiative(form, initiative, request.user)
    if request.POST.get("action") == "submit":
        return _submit(request, initiative.pk)
    return redirect("catalog:detail", pk=initiative.pk)


def _edit(request, initiative):
    services.require_author(initiative, request.user)
    if initiative.status not in services.EDITABLE:
        raise PermissionDenied
    form_data = (request.POST, request.FILES) if request.method == "POST" else ()
    form = InitiativeForm(*form_data, instance=initiative)
    if request.method == "POST" and form.is_valid():
        return _save(request, form, form.save(commit=False))
    return render(request, "catalog/form.html", {
        "form": form, "heading": gettext("Исправить идею"), "initiative_id": initiative.pk,
        "needs_revision": initiative.status == Status.NEEDS_REVISION,
        **_map_context(),
    })


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def submit(request, pk):
    return _submit(request, pk, confirmation=request.POST.get("confirmation", ""))


@login_required
@never_cache
@require_GET
def submission_preview(request, pk):
    if not services.can_write(request.user):
        raise PermissionDenied
    initiative = get_object_or_404(Initiative, pk=pk)
    services.require_author(initiative, request.user)
    if initiative.status in services.EDITABLE and (warning := services.submission_warning(initiative)):
        return render(request, "catalog/confirm_submission.html", {"id": pk, "warning": warning})
    return redirect("catalog:detail", pk=pk)


def _submit(request, pk, *, confirmation=""):
    result = services.submit(pk, request.user, confirmation=confirmation)
    if isinstance(result, services.SubmissionWarning):
        return redirect("catalog:submission_preview", pk=pk)
    if result:
        messages.error(request, result)
    else:
        messages.success(
            request,
            gettext(
                "Идея отправлена на модерацию. Она пока не видна в каталоге. "
                "Статус можно проверить в личном кабинете."
            ),
        )
    return redirect("catalog:detail", pk=pk)
