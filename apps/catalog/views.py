from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Exists, Func, OuterRef, Q, TextField, Value
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.polls.presentation import round_context
from apps.polls.services import is_organizer, public_rounds
from apps.surveys.models import Survey

from . import assistant, services
from .forms import CatalogFilter, CommentForm, InitiativeForm, ModerationForm
from .models import Comment, Favorite, Initiative, Photo
from .presentation import DEMO_PHOTOS, card_rows, decorate_card, open_polls, order_catalog

Status = Initiative.Status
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
        for key, limit in (
            ("q", 200), ("territory", 48), ("topic", 12), ("voting", 12), ("sort", 12), ("page", 12),
        )
        if key in request.GET and len(request.GET[key]) <= limit
    }


@never_cache
@require_GET
def index(request):
    form = CatalogFilter(request)
    published = Initiative.objects.filter(status=Status.PUBLISHED)
    items = form.apply(published)
    if form.is_valid():
        if query := form.cleaned_data["q"]:
            items = items.alias(
                search_title=_search_text("title"), search_description=_search_text("description"),
                search_address=_search_text("address"),
            ).filter(
                Q(search_title__contains=query.lower()) | Q(search_description__contains=query.lower())
                | Q(search_address__contains=query.lower())
            )
        if topic := form.cleaned_data["topic"]:
            items = items.filter(topic=topic)
    else:
        items = items.none()
    params = _catalog_query(request)
    rows = card_rows(items)
    if form.is_valid() and form.cleaned_data["voting"]:
        rows = rows.filter(voting=form.cleaned_data["voting"] == "open")
    rows = order_catalog(rows, form.cleaned_data.get("sort"))
    page = Paginator(rows, 20).get_page(params.pop("page", None))
    page.object_list = [decorate_card(row) for row in page.object_list]
    detail_params = {**params, "page": page.number} if page.number > 1 else params
    return render(request, "catalog/index.html", {
        "topics": [(key, "Дороги" if key == "transport" else name) for key, name in Initiative.Topic.choices
                   if key != "other" or published.filter(topic="other").exists()],
        "spotlight": open_polls().order_by("ends_at").values("id", "ballot__question", "ends_at").first(),
        "write_enabled": settings.CATALOG_WRITE_ENABLED,
        "form": form, "page": page, "has_published": bool(page.paginator.count) or published.exists(),
        "query_string": urlencode(params), "detail_query": urlencode(detail_params),
        "can_create": services.can_write(request.user),
        "can_moderate": services.can_moderate(request.user),
    })


def _moderator_access(initiative, user):
    return (initiative.status == Status.IN_MODERATION and services.can_moderate(user)
            and not services.is_author(initiative, user))


def _detail(request, initiative, *, moderation_form=None, comment_form=None, status=200):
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
    photos = initiative.photos.order_by("pk")
    if not (owner or moderator):
        photos = photos.filter(approved=True)
    visible = Q(state=Comment.State.APPROVED)
    if request.user.is_authenticated:
        visible |= Q(author=request.user)
    if services.can_moderate(request.user):
        visible |= Q(state=Comment.State.PENDING)
    comments = []
    if published:
        for comment in initiative.comments.filter(visible).select_related("author").order_by("-pk"):
            comments.append({"author": comment.author.public_name, "text": comment.text,
                             "date": comment.created_at, "state": comment.get_state_display()})
    can_favorite = published and services.can_write(request.user)
    favorite_saved = can_favorite and Favorite.objects.filter(account=request.user, initiative=initiative).exists()
    params = urlencode(_catalog_query(request))
    back_url = reverse("catalog:index")
    if params:
        back_url += "?" + params
    return render(request, "catalog/detail.html", {
        "id": initiative.pk, "title": initiative.title, "description": initiative.description,
        "address": initiative.address, "solution": initiative.solution, "author": initiative.author.public_name,
        "created": initiative.created_at, "photos": photos.values_list("pk", flat=True),
        "demo_photo": DEMO_PHOTOS.get(initiative.demo_slug), "concept": initiative.demo_slug == "lermontova",
        "comments": comments, "comment_form": comment_form or CommentForm(),
        "can_comment": services.can_write(request.user), "write_enabled": settings.CATALOG_WRITE_ENABLED,
        "topic": initiative.get_topic_display(), "citywide": initiative.citywide,
        "territory": initiative.territory.name if initiative.territory_id else "",
        "latitude": initiative.latitude, "longitude": initiative.longitude,
        "state": initiative.status, "state_label": initiative.get_status_display(),
        "can_favorite": can_favorite,
        "favorite_saved": favorite_saved,
        "favorite_query": params,
        "can_edit": owner and services.can_write(request.user) and initiative.status in services.EDITABLE,
        "moderation_form": (moderation_form or ModerationForm()) if moderator else None,
        "can_create_survey": published and is_organizer(request.user),
        "surveys": (
            Survey.objects.filter(initiative=initiative).order_by("-pk").values("id", "purpose")
            if published else []
        ),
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
    groups = {status: [] for status in Status}
    for item in _personal_rows(Initiative.objects.filter(author=request.user).order_by("-pk")):
        groups[item["status"]].append(item)
    return render(request, "catalog/personal.html", {
        "heading": "Мои инициативы",
        "groups": [(status.label, groups[status]) for status in (
            Status.IN_MODERATION, Status.PUBLISHED, Status.NEEDS_REVISION, Status.DRAFT,
        ) if groups[status]],
        "can_create": services.can_write(request.user),
    })


def _personal_rows(items):
    return items.annotate(
        voting=Exists(open_polls().filter(ballot__initiative_id=OuterRef("pk"))),
    ).values("id", "title", "status", "voting")


@login_required
@never_cache
@require_GET
def favorites(request):
    items = Initiative.objects.filter(
        status=Status.PUBLISHED, favorites__account=request.user,
    ).order_by("-favorites__pk")
    return render(request, "catalog/personal.html", {
        "heading": "Избранное", "favorite_list": True, "items": _personal_rows(items),
        "can_remove": services.can_write(request.user),
    })


@login_required
@never_cache
@require_POST
def favorite(request, pk):
    if not services.can_write(request.user):
        raise PermissionDenied
    action = request.POST.get("action")
    if action == "add":
        initiative = get_object_or_404(Initiative, pk=pk, status=Status.PUBLISHED)
        Favorite.objects.get_or_create(account=request.user, initiative=initiative)
    elif action == "remove":
        Favorite.objects.filter(account=request.user, initiative_id=pk).delete()
    else:
        return HttpResponseBadRequest()
    if request.POST.get("source") == "favorites":
        return redirect("catalog:favorites")
    target = reverse("catalog:detail", args=[pk])
    params = urlencode(_catalog_query(request))
    return redirect(f"{target}?{params}" if params else target)


@login_required
@never_cache
@require_GET
def queue(request):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    items = Initiative.objects.filter(status=Status.IN_MODERATION).exclude(author=request.user).order_by("id")
    return render(request, "catalog/worklist.html", {
        "heading": "Очередь модерации", "empty": "Новых инициатив нет",
        "items": items.values("id", "title"),
        "pending_comments": Comment.objects.filter(state=Comment.State.PENDING, initiative__status=Status.PUBLISHED)
            .exclude(author=request.user).order_by("pk").values("id", "text", "initiative__title"),
    })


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
            _save_form(request, form, initiative)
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
    topic = request.POST.get("topic")
    advice = ""
    if topic not in Initiative.Topic.values:
        if request.headers.get("Accept") != "application/json":
            messages.info(request, "Выберите тему для подсказки.")
    else:
        try:
            advice = assistant.suggest(topic)
        except assistant.SuggestionUnavailable:
            if request.headers.get("Accept") != "application/json":
                messages.info(request, "Подсказка недоступна. Можно продолжить вручную.")
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"advice": advice})
    fields = InitiativeForm.Meta.fields
    initial = {key: request.POST.get(key, "") for key in fields}
    initial["citywide"] = "citywide" in request.POST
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


def _save_form(request, form, initiative):
    initiative.save()
    if remove := form.cleaned_data.get("remove_photos"):
        initiative.photos.filter(pk__in=remove).delete()
    Photo.objects.bulk_create(Photo(initiative=initiative, image=data) for data in form.cleaned_data["photos"])
    if request.POST.get("action") == "submit":
        error = services.submit(initiative.pk, request.user)
        if error:
            messages.error(request, error)
        else:
            messages.success(request, "Идея отправлена на модерацию. Статус можно проверить в личном кабинете.")


def _edit(request, initiative):
    services.require_author(initiative, request.user)
    if initiative.status not in services.EDITABLE:
        raise PermissionDenied
    form_data = (request.POST, request.FILES) if request.method == "POST" else ()
    form = InitiativeForm(*form_data, instance=initiative)
    if request.method == "POST" and form.is_valid():
        _save_form(request, form, form.save(commit=False))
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


@require_GET
@never_cache
def photo(request, pk):
    item = get_object_or_404(Photo.objects.select_related("initiative"), pk=pk)
    idea = item.initiative
    if not (item.approved and idea.status == Status.PUBLISHED
            or services.is_author(idea, request.user) or _moderator_access(idea, request.user)):
        raise Http404
    return HttpResponse(bytes(item.image), content_type="image/jpeg")


@login_required
@sensitive_post_parameters()
@require_POST
def comment(request, pk):
    if not services.can_write(request.user):
        raise PermissionDenied
    idea = get_object_or_404(Initiative, pk=pk, status=Status.PUBLISHED)
    form = CommentForm(request.POST)
    if not form.is_valid():
        return _detail(request, idea, comment_form=form, status=400)
    Comment.objects.create(initiative=idea, author=request.user, text=form.cleaned_data["text"])
    messages.success(request, "Комментарий отправлен на модерацию.")
    return redirect(reverse("catalog:detail", args=[pk]) + "#discussion")


@login_required
@require_POST
def review_comment(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    state = {"publish": Comment.State.APPROVED, "reject": Comment.State.REJECTED}.get(request.POST.get("action"))
    if not state:
        return HttpResponse(status=400)
    changed = Comment.objects.filter(pk=pk, state=Comment.State.PENDING, initiative__status=Status.PUBLISHED).exclude(
        author=request.user).update(state=state)
    if not changed:
        raise Http404
    messages.success(request, "Решение по комментарию сохранено.")
    return redirect("catalog:queue")
