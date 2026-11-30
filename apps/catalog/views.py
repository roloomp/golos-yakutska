from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Func, Q, TextField, Value
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.polls.presentation import round_context
from apps.polls.services import public_rounds

from . import services
from .forms import CatalogFilter, InitiativeForm, ModerationForm
from .models import Initiative

Status = Initiative.Status
LIST_FIELDS = ("id", "title", "territory__name")
# PostgreSQL with locale C does not fold Cyrillic case.
SEARCH_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯҔҤӨҺҮ"
SEARCH_LOWER = SEARCH_UPPER.lower()


def _search_text(field):
    return Func(
        field, Value(SEARCH_UPPER), Value(SEARCH_LOWER), function="TRANSLATE",
        output_field=TextField(),
    )


def _catalog_query(request):
    return {
        key: request.GET[key]
        for key, limit in (("q", 200), ("territory", 48), ("page", 12))
        if key in request.GET and 0 < len(request.GET[key]) <= limit
    }


@never_cache
@require_GET
def index(request):
    form = CatalogFilter(request.GET)
    published = Initiative.objects.filter(status=Status.PUBLISHED)
    items = published.order_by("-id")
    if form.is_valid():
        if query := form.cleaned_data["q"]:
            items = items.alias(
                search_title=_search_text("title"), search_description=_search_text("description"),
            ).filter(
                Q(search_title__contains=query.lower()) | Q(search_description__contains=query.lower())
            )
        if territory := form.cleaned_data["territory"]:
            items = items.filter(territory=territory)
    else:
        items = items.none()
    params = _catalog_query(request)
    page = Paginator(items.values(*LIST_FIELDS), 20).get_page(params.pop("page", None))
    detail_params = {**params, "page": page.number} if page.number > 1 else params
    return render(request, "catalog/index.html", {
        "form": form, "page": page, "has_published": bool(page.paginator.count) or published.exists(),
        "query_string": urlencode(params), "detail_query": urlencode(detail_params),
        "can_create": services.can_write(request.user),
        "can_moderate": services.can_moderate(request.user),
    })


def _moderator_access(initiative, user):
    return initiative.status == Status.IN_MODERATION and services.can_moderate(user)


def _detail(request, initiative, *, moderation_form=None, status=200):
    owner = services.is_author(initiative, request.user)
    moderator = _moderator_access(initiative, request.user)
    if initiative.status != Status.PUBLISHED and not (owner or moderator):
        raise Http404
    published = initiative.status == Status.PUBLISHED
    rounds = []
    events = []
    if published:
        visible_rounds = public_rounds().filter(ballot__initiative_id=initiative.pk).select_related(
            "ballot", "review"
        ).prefetch_related("options").order_by("-starts_at", "-pk")
        rounds = [round_context(round_, request.user, on_initiative=True) for round_ in visible_rounds]
    if owner or moderator:
        events = [{
            "state": event.get_next_status_display(), "reason": event.reason, "date": event.created_at,
        } for event in initiative.status_events.all()]
    params = urlencode(_catalog_query(request))
    back_url = reverse("catalog:index")
    if params:
        back_url += "?" + params
    return render(request, "catalog/detail.html", {
        "id": initiative.pk, "title": initiative.title, "description": initiative.description,
        "territory": initiative.territory.name if initiative.territory_id else "",
        "latitude": initiative.latitude, "longitude": initiative.longitude,
        "state": initiative.status, "state_label": initiative.get_status_display(),
        "can_edit": owner and services.can_write(request.user) and initiative.status in services.EDITABLE,
        "moderation_form": (moderation_form or ModerationForm()) if moderator else None,
        "events": events, "rounds": rounds, "back_url": back_url,
    }, status=status)


@never_cache
@require_GET
def detail(request, pk):
    initiative = get_object_or_404(Initiative.objects.select_related("territory"), pk=pk)
    return _detail(request, initiative)


@login_required
@never_cache
@require_GET
def mine(request):
    items = Initiative.objects.filter(author=request.user).order_by("-id")
    return render(request, "catalog/worklist.html", {
        "heading": "Мои инициативы", "empty": "У вас пока нет инициатив.",
        "items": [{"id": item.pk, "title": item.title, "state": item.get_status_display()} for item in items],
        "can_create": services.can_write(request.user),
    })


@login_required
@never_cache
@require_GET
def queue(request):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    items = Initiative.objects.filter(status=Status.IN_MODERATION).order_by("id")
    return render(request, "catalog/worklist.html", {
        "heading": "Очередь модерации", "empty": "Новых инициатив нет",
        "items": items.values("id", "title"),
    })


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def create(request):
    if not services.can_write(request.user):
        raise PermissionDenied
    form = InitiativeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        initiative = form.save(commit=False)
        initiative.author = request.user
        initiative.save()
        return redirect("catalog:detail", pk=initiative.pk)
    return render(request, "catalog/form.html", {"form": form, "heading": "Новая инициатива"})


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


def _edit(request, initiative):
    services.require_author(initiative, request.user)
    if initiative.status not in services.EDITABLE:
        raise PermissionDenied
    form = InitiativeForm(request.POST if request.method == "POST" else None, instance=initiative)
    if request.method == "POST" and form.is_valid():
        form.save()
        return redirect("catalog:detail", pk=initiative.pk)
    return render(request, "catalog/form.html", {
        "form": form, "heading": "Исправить идею", "initiative_id": initiative.pk,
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


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def moderate(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    form = ModerationForm(request.POST)
    if not form.is_valid():
        initiative = get_object_or_404(Initiative, pk=pk)
        if not _moderator_access(initiative, request.user):
            raise PermissionDenied
        return _detail(request, initiative, moderation_form=form, status=400)
    error = services.moderate(pk, request.user, **form.cleaned_data)
    if error:
        messages.error(request, error)
    elif form.cleaned_data["action"] == "publish":
        messages.success(request, "Инициатива опубликована")
        return redirect("catalog:detail", pk=pk)
    else:
        messages.success(request, "Возвращена на доработку")
    return redirect("catalog:queue")
