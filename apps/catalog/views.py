import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Exists, F, Func, OuterRef, Q, Subquery, TextField, Value
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.notifications import sync_favorite_notifications
from apps.polls.presentation import round_context, with_round_activity
from apps.polls.services import is_organizer, public_rounds
from apps.surveys.models import Survey
from config.audit import log_committed, log_event
from config.errors import error_response

from . import assistant, services
from .forms import (
    CatalogFilter,
    CommentReportForm,
    EditCommentForm,
    InitiativeForm,
    ModerationForm,
    ModerationQueueFilter,
    NewCommentForm,
    ReviewCommentForm,
    ReviewCommentReportForm,
)
from .models import Category, Comment, CommentReport, Favorite, Initiative, Photo
from .presentation import DEMO_PHOTOS, card_rows, decorate_card, open_polls, order_catalog
from .statistics import statistics_context

Status = Initiative.Status
# PostgreSQL with locale C does not fold Cyrillic case.
SEARCH_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯҔҤӨҺҮ"
SEARCH_LOWER = SEARCH_UPPER.lower()


def _search_text(field):
    return Func(
        field, Value(SEARCH_UPPER), Value(SEARCH_LOWER), function="TRANSLATE",
        output_field=TextField(),
    )


def _search_initiatives(items, query):
    if not query:
        return items
    query = query.lower()
    return items.alias(
        search_title=_search_text("title"), search_description=_search_text("description"),
        search_address=_search_text("address"),
    ).filter(
        Q(search_title__contains=query) | Q(search_description__contains=query) | Q(search_address__contains=query)
    )


def _catalog_query(request):
    return {
        key: request.GET[key]
        for key, limit in (
            ("q", 200), ("territory", 48), ("topic", 48), ("voting", 12), ("sort", 12), ("page", 12),
        )
        if key in request.GET and len(request.GET[key]) <= limit
    }


@never_cache
@login_required
@permission_required("catalog.view_statistics", raise_exception=True)
@require_GET
def statistics(request):
    return render(request, "catalog/statistics.html", statistics_context())


@never_cache
@require_GET
def index(request):
    form = CatalogFilter(request)
    published = Initiative.objects.filter(status=Status.PUBLISHED)
    items = form.apply(published)
    if form.is_valid():
        items = _search_initiatives(items, form.cleaned_data["q"])
        if category := form.cleaned_data["topic"]:
            items = items.filter(category=category)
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
        "categories": Category.objects.values_list("slug", "name"),
        "spotlight": open_polls().order_by("ends_at").values("id", "ballot__question", "ends_at").first(),
        "write_enabled": settings.CATALOG_WRITE_ENABLED,
        "form": form, "page": page, "has_published": bool(page.paginator.count) or published.exists(),
        "query_string": urlencode(params), "detail_query": urlencode(detail_params),
        "can_create": services.can_write(request.user),
        "can_moderate": services.can_moderate(request.user),
    })


def _moderator_access(initiative, user):
    return (initiative.status != Status.DRAFT and services.can_moderate(user)
            and not services.is_author(initiative, user))


def _moderation_history(initiative, moderator):
    actions = {
        (Status.DRAFT, Status.IN_MODERATION): "Отправлена на модерацию",
        (Status.NEEDS_REVISION, Status.IN_MODERATION): "Повторно отправлена на модерацию",
        (Status.IN_MODERATION, Status.NEEDS_REVISION): "Возвращена на доработку",
        (Status.IN_MODERATION, Status.PUBLISHED): "Опубликована",
    }
    events = initiative.status_events.order_by("-created_at", "-pk")
    if moderator:
        events = events.select_related("actor").only(
            "initiative_id", "actor__display_name", "previous_status", "next_status", "reason", "created_at",
        )
    return [{
        "action": actions.get((event.previous_status, event.next_status), event.get_next_status_display()),
        "moderator": event.actor.public_name if moderator and event.previous_status == Status.IN_MODERATION else "",
        "reason": event.reason if moderator or event.next_status == Status.NEEDS_REVISION else "",
        "date": event.created_at,
    } for event in events]


def _discussion_query(request):
    params = _catalog_query(request)
    if request.GET.get("comments_sort") == "oldest":
        params["comments_sort"] = "oldest"
    page = request.GET.get("comments_page", "")
    if page and len(page) <= 12:
        params["comments_page"] = page
    return QueryDict(urlencode(params))


def _discussion_url(pk, query):
    return reverse("catalog:detail", args=[pk], query=query, fragment="discussion")


def _comment_page(initiative, user, query, comment_id=None):
    visible = Q(state=Comment.State.APPROVED)
    if user.is_authenticated:
        visible |= Q(author=user)
    if services.can_moderate(user):
        visible |= Q(state=Comment.State.PENDING)
        if comment_id is not None:
            visible |= Q(pk=comment_id)
    order = ("display_date", "pk") if query.get("comments_sort") == "oldest" else ("-display_date", "-pk")
    items = initiative.comments.filter(visible).select_related("author").annotate(
        display_date=Coalesce("published_at", "created_at"),
    ).only("initiative_id", "author__display_name", "text", "state", "edited_at").order_by(*order)
    if comment_id is not None:
        items = list(items.filter(pk=comment_id))
    page = Paginator(items, 10).get_page(query.get("comments_page"))
    page.object_list = [{
        "id": item.pk, "author": item.author.public_name, "text": item.text,
        "author_url": (
            reverse("accounts:public_profile", args=[item.author_id]) if item.state == Comment.State.APPROVED else ""
        ),
        "date": item.display_date, "edited_at": item.edited_at, "state": item.get_state_display(),
        "can_manage": services.can_manage_comment(item, user),
        "can_report": item.state == Comment.State.APPROVED and services.can_write(user),
    } for item in page.object_list]
    return page


def _detail(request, initiative, *, moderation_form=None, comment_form=None, comment_id=None, status=200):
    owner = services.is_author(initiative, request.user)
    moderator = _moderator_access(initiative, request.user)
    if initiative.status != Status.PUBLISHED and not (owner or moderator):
        raise Http404
    published = initiative.status == Status.PUBLISHED
    can_review = moderator and initiative.status == Status.IN_MODERATION
    rounds = []
    if published:
        visible_rounds = with_round_activity(
            public_rounds().filter(ballot__initiative_id=initiative.pk), request.user,
        ).select_related("ballot", "review").prefetch_related("options").order_by("-starts_at", "-pk")
        rounds = [round_context(round_, request.user, on_initiative=True) for round_ in visible_rounds]
    events = _moderation_history(initiative, moderator) if owner or moderator else []
    photos = initiative.photos.order_by("pk")
    if not (owner or (moderator and not published)):
        photos = photos.filter(approved=True)
    discussion_query = _discussion_query(request)
    comments = _comment_page(initiative, request.user, discussion_query, comment_id) if published else None
    if comment_id is not None and not comments:
        raise Http404
    can_favorite = published and services.can_write(request.user)
    favorite_saved = can_favorite and Favorite.objects.filter(account=request.user, initiative=initiative).exists()
    params = urlencode(_catalog_query(request))
    back_url = reverse("catalog:index")
    if params:
        back_url += "?" + params
    return render(request, "catalog/detail.html", {
        "id": initiative.pk, "title": initiative.title, "description": initiative.description,
        "address": initiative.address, "solution": initiative.solution, "author": initiative.author.public_name,
        "author_url": reverse("accounts:public_profile", args=[initiative.author_id]) if published else "",
        "created": initiative.created_at, "photos": photos.values_list("pk", flat=True),
        "demo_photo": DEMO_PHOTOS.get(initiative.demo_slug), "concept": initiative.demo_slug == "lermontova",
        "comments": comments, "comment_form": comment_form or NewCommentForm(),
        "discussion_query": discussion_query,
        "focused_comment": comment_id,
        "discussion_url": _discussion_url(initiative.pk, discussion_query),
        "can_comment": services.can_write(request.user), "write_enabled": settings.CATALOG_WRITE_ENABLED,
        "category": initiative.category.name if initiative.category_id else "", "citywide": initiative.citywide,
        "territory": initiative.territory.name if initiative.territory_id else "",
        "latitude": initiative.latitude, "longitude": initiative.longitude,
        "state": initiative.status, "state_label": initiative.get_status_display(),
        "can_favorite": can_favorite,
        "favorite_saved": favorite_saved,
        "favorite_query": params,
        "can_edit": owner and services.can_write(request.user) and initiative.status in services.EDITABLE,
        "moderation_form": (
            moderation_form or ModerationForm(initial={"submission_id": initiative.submission_id})
            if can_review else None
        ),
        "moderator_view": moderator,
        "can_create_survey": published and is_organizer(request.user),
        "surveys": (
            Survey.objects.filter(initiative=initiative).order_by("-pk").values("id", "purpose")
            if published else []
        ),
        "events": events, "rounds": rounds, "back_url": back_url,
    }, status=status)


def _detail_items():
    return Initiative.objects.select_related("author", "territory", "category").only(
        "author__display_name", "territory__name", "category__name", "title", "description",
        "address", "solution", "created_at", "demo_slug", "citywide", "latitude", "longitude", "status",
    )


@never_cache
@require_GET
def detail(request, pk):
    items = _detail_items()
    if services.can_moderate(request.user):
        items = items.annotate(submission_id=Subquery(services.submission_events(OuterRef("pk")).values("pk")[:1]))
    initiative = get_object_or_404(items, pk=pk)
    return _detail(request, initiative)


@never_cache
@require_GET
def comment_detail(request, pk, comment_id):
    initiative = get_object_or_404(_detail_items(), pk=pk, status=Status.PUBLISHED)
    return _detail(request, initiative, comment_id=comment_id)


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
    if action not in ("add", "remove"):
        return error_response(request, 400, message="Откройте инициативу и повторите действие с избранным.")
    with transaction.atomic():
        if action == "add":
            initiative = services.locked_initiative(pk)
            if initiative.status != Status.PUBLISHED:
                raise Http404
            _, changed = Favorite.objects.get_or_create(account=request.user, initiative=initiative)
        else:
            initiative = Initiative.objects.select_for_update().filter(pk=pk).first()
            changed, _ = Favorite.objects.filter(account=request.user, initiative_id=pk).delete()
        if changed:
            sync_favorite_notifications(initiative, request.user.pk, added=action == "add")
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
    form = ModerationQueueFilter(request.GET)
    items = ()
    empty = "Нет заявок по выбранным фильтрам"
    if form.is_valid():
        status = form.cleaned_data["status"] or Status.IN_MODERATION
        query = form.cleaned_data["q"]
        newest = form.cleaned_data["sort"] == "newest"
        items = Initiative.objects.filter(status=status).exclude(author=request.user).annotate(
            submitted_at=Subquery(services.submission_events(OuterRef("pk")).values("created_at")[:1]),
        )
        order = F("submitted_at").desc(nulls_last=True) if newest else F("submitted_at").asc(nulls_last=True)
        items = _search_initiatives(items, query).order_by(order, "-pk" if newest else "pk").values(
            "id", "title", "submitted_at",
        )
        if status == Status.IN_MODERATION and not query:
            empty = "Новых инициатив нет"
    return render(request, "catalog/worklist.html", {
        "heading": "Очередь модерации", "empty": empty, "filter_form": form,
        "items": items,
        "pending_comments": Comment.objects.filter(state=Comment.State.PENDING, initiative__status=Status.PUBLISHED)
            .exclude(author=request.user).order_by("pk").values("id", "text", "initiative__title", "edited_at"),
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
    advice = ""
    try:
        category = Category.objects.get(pk=request.POST.get("category"))
    except (Category.DoesNotExist, ValueError):
        if request.headers.get("Accept") != "application/json":
            messages.info(request, "Выберите категорию для подсказки.")
    else:
        try:
            advice = assistant.suggest(category)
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
    creating = initiative.pk is None
    initiative.save()
    if creating:
        log_committed(
            "initiative.created", user_id=request.user.pk, object_type="initiative", object_id=initiative.pk,
            status=initiative.status,
        )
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


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def moderate(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    form = ModerationForm(request.POST)
    if not form.is_valid():
        initiative = get_object_or_404(_detail_items(), pk=pk)
        if initiative.status != Status.IN_MODERATION or not _moderator_access(initiative, request.user):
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
    if not (item.approved and idea.status == Status.PUBLISHED or services.is_author(idea, request.user)
            or (idea.status != Status.PUBLISHED and _moderator_access(idea, request.user))):
        raise Http404
    return HttpResponse(
        bytes(item.image), content_type="image/jpeg",
        headers={"Cross-Origin-Resource-Policy": "same-origin"},
    )


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def comment(request, pk):
    if not services.can_write(request.user):
        raise PermissionDenied
    form = NewCommentForm(request.POST)
    valid = form.is_valid()
    items = Initiative.objects.only("pk") if valid else _detail_items()
    idea = get_object_or_404(items, pk=pk, status=Status.PUBLISHED)
    if not valid:
        return _detail(request, idea, comment_form=form, status=400)
    text = form.cleaned_data["text"]
    if submission_id := form.cleaned_data["submission_id"]:
        Comment.objects.get_or_create(
            initiative=idea, author=request.user, submission_id=submission_id, defaults={"text": text},
        )
    else:
        Comment.objects.create(initiative=idea, author=request.user, text=text)
    messages.success(request, "Комментарий отправлен на модерацию.")
    return redirect(_discussion_url(pk, _discussion_query(request)))


def _get_manageable_comment(request, pk, comment_id, *, lock=False):
    items = Comment.objects.filter(initiative_id=pk, initiative__status=Status.PUBLISHED)
    if lock:
        items = items.select_for_update(of=("self",))
    item = get_object_or_404(items, pk=comment_id)
    if not services.can_manage_comment(item, request.user):
        log_event(
            "permission_denied", user_id=request.user.pk, object_type="comment", object_id=item.pk,
            status_code=404, level=logging.WARNING,
        )
        raise Http404
    return item


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def edit_comment(request, pk, comment_id):
    query = _discussion_query(request)
    back_url = _discussion_url(pk, query)
    status = 200
    if request.method == "POST":
        with transaction.atomic():
            item = _get_manageable_comment(request, pk, comment_id, lock=True)
            form = EditCommentForm(request.POST)
            if not form.is_valid():
                status = 400
            elif form.cleaned_data["text"] == item.text:
                return redirect(back_url)
            elif form.cleaned_data["revision"] != item.edited_at:
                messages.error(request, "Комментарий уже изменён. Проверьте текущий текст перед редактированием.")
                return redirect(reverse("catalog:edit_comment", args=[pk, comment_id], query=query))
            else:
                if item.state == Comment.State.APPROVED and item.published_at is None:
                    item.published_at = item.created_at
                item.text = form.cleaned_data["text"]
                item.edited_at = timezone.now()
                item.state = Comment.State.PENDING
                item.save(update_fields=["text", "edited_at", "state", "published_at"])
                messages.success(request, "Изменённый комментарий отправлен на модерацию.")
                return redirect(back_url)
    else:
        item = _get_manageable_comment(request, pk, comment_id)
        form = EditCommentForm(initial={
            "text": item.text, "revision": item.edited_at.isoformat() if item.edited_at else "",
        })
    return render(request, "catalog/comment_edit.html", {"form": form, "back_url": back_url}, status=status)


@login_required
@never_cache
@require_POST
def delete_comment(request, pk, comment_id):
    with transaction.atomic():
        item = _get_manageable_comment(request, pk, comment_id, lock=True)
        item.delete()
    messages.success(request, "Комментарий удалён.")
    return redirect(_discussion_url(pk, _discussion_query(request)))


@login_required
@require_POST
def review_comment(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    form = ReviewCommentForm(request.POST)
    if not form.is_valid():
        return error_response(request, 400, message="Обновите очередь модерации и выберите решение по комментарию.")
    items = Comment.objects.filter(
        pk=pk, state=Comment.State.PENDING, edited_at=form.cleaned_data["revision"],
        initiative__status=Status.PUBLISHED,
    ).exclude(author=request.user)
    status = Comment.State.APPROVED if form.cleaned_data["action"] == "publish" else Comment.State.REJECTED
    if status == Comment.State.APPROVED:
        changed = items.update(
            state=status, published_at=Coalesce("published_at", Value(timezone.now())),
        )
    else:
        changed = items.update(state=status)
    if not changed:
        raise Http404
    log_committed(
        "comment.moderated", user_id=request.user.pk, object_type="comment", object_id=pk,
        previous_status=Comment.State.PENDING, status=status,
    )
    messages.success(request, "Решение по комментарию сохранено.")
    return redirect("catalog:queue")


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def report_comment(request, pk, comment_id):
    if not services.can_write(request.user):
        raise PermissionDenied
    target = Comment.objects.filter(
        pk=comment_id, initiative_id=pk, initiative__status=Status.PUBLISHED, state=Comment.State.APPROVED,
    )
    back_url = _discussion_url(pk, _discussion_query(request))
    form = CommentReportForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            item = get_object_or_404(target.select_for_update(of=("self",)))
            _, created = CommentReport.objects.get_or_create(
                comment=item, reporter=request.user,
                defaults={"initiative_id": pk, "reason": form.cleaned_data["reason"]},
            )
        if created:
            messages.success(request, "Жалоба отправлена модератору.")
        else:
            messages.info(request, "Вы уже отправили жалобу на этот комментарий.")
        return redirect(back_url)
    item = get_object_or_404(target)
    return render(request, "catalog/comment_report.html", {
        "form": form, "text": item.text, "back_url": back_url,
    }, status=400 if form.is_bound else 200)


@login_required
@never_cache
@require_GET
def comment_reports(request):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    reports = CommentReport.objects.select_related("comment", "initiative", "reporter", "reviewer").order_by(
        "-reviewed_at", "-pk",
    ).only(
        "comment__state", "initiative__title", "reporter__display_name", "reviewer__display_name",
        "status", "reason", "created_at", "reviewed_at",
    )
    page = Paginator(reports, 20).get_page(request.GET.get("page"))
    return render(request, "catalog/comment_reports.html", {"page": page})


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def review_comment_report(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    form = ReviewCommentReportForm(request.POST)
    if not form.is_valid():
        return error_response(request, 400, message="Обновите список жалоб и выберите решение по жалобе.")
    report = get_object_or_404(CommentReport.objects.only("pk"), pk=pk)
    changed = CommentReport.objects.filter(pk=report.pk, status=CommentReport.Status.PENDING).update(
        status=form.cleaned_data["status"], reviewed_at=timezone.now(), reviewer=request.user,
    )
    if changed:
        log_committed(
            "comment_report.moderated", user_id=request.user.pk, object_type="comment_report", object_id=report.pk,
            previous_status=CommentReport.Status.PENDING, status=form.cleaned_data["status"],
        )
        messages.success(request, "Решение по жалобе сохранено.")
    else:
        messages.info(request, "Эта жалоба уже рассмотрена.")
    return redirect("catalog:comment_reports")
