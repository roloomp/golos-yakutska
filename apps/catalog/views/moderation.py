from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import F, OuterRef, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST

from apps.ai.moderation import report_lines

from .. import services
from ..detail import detail_context, detail_items, moderator_access
from ..feed import search_initiatives
from ..filters import ModerationQueueFilter
from ..forms import ModerationForm
from ..models import Comment, Initiative, InitiativeCorrection

Status = Initiative.Status


@login_required
@never_cache
@require_GET
def queue(request):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    form = ModerationQueueFilter(request.GET)
    items = ()
    empty = gettext("Нет заявок по выбранным фильтрам")
    if form.is_valid():
        status = form.cleaned_data["status"] or Status.IN_MODERATION
        query = form.cleaned_data["q"]
        newest = form.cleaned_data["sort"] == "newest"
        items = Initiative.objects.filter(status=status).exclude(author=request.user).annotate(
            submitted_at=Subquery(services.submission_events(OuterRef("pk")).values("created_at")[:1]),
        )
        order = F("submitted_at").desc(nulls_last=True) if newest else F("submitted_at").asc(nulls_last=True)
        items = search_initiatives(items, query).order_by(order, "-pk" if newest else "pk").values(
            "id", "title", "submitted_at", "text_report",
        )
        for item in items:
            item["text_review"] = report_lines(item["text_report"])
        if status == Status.IN_MODERATION and not query:
            empty = gettext("Новых инициатив нет")
    comments = Comment.objects.filter(state=Comment.State.PENDING, initiative__status=Status.PUBLISHED).exclude(
        author=request.user,
    ).order_by("pk").values("id", "text", "initiative__title", "edited_at", "text_report")
    for comment in comments:
        comment["text_review"] = report_lines(comment["text_report"])
    return render(request, "catalog/worklist.html", {
        "heading": gettext("Очередь модерации"), "empty": empty, "filter_form": form,
        "items": items,
        "pending_corrections": InitiativeCorrection.objects.filter(
            status=InitiativeCorrection.Status.PENDING, initiative__status=Status.PUBLISHED,
        ).exclude(initiative__author=request.user).exclude(author=request.user).order_by("created_at", "pk").values(
            "id", "initiative_id", "initiative__title", "created_at",
        ),
        "pending_comments": comments,
    })


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def classify(request, pk):
    services.classify(pk, request.user, request.POST.get("kind"))
    messages.success(request, gettext("Тип инициативы сохранён"))
    return redirect("catalog:detail", pk=pk)


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def merge(request, pk):
    try:
        target = int(request.POST.get("target", ""))
    except ValueError:
        raise PermissionDenied from None
    error = services.merge_local(pk, target, request.user)
    if error:
        messages.error(request, error)
        return redirect("catalog:detail", pk=pk)
    messages.success(request, gettext("Локальные инициативы объединены"))
    return redirect("catalog:detail", pk=target)


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def moderate(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    form = ModerationForm(request.POST)
    if not form.is_valid():
        initiative = get_object_or_404(detail_items(), pk=pk)
        if initiative.status != Status.IN_MODERATION or not moderator_access(initiative, request.user):
            raise PermissionDenied
        return render(
            request, "catalog/detail.html", detail_context(request, initiative, moderation_form=form), status=400,
        )
    error = services.moderate(pk, request.user, **form.cleaned_data)
    if error:
        messages.error(request, error)
    elif form.cleaned_data["action"] == "publish":
        messages.success(request, gettext("Инициатива опубликована"))
        return redirect("catalog:detail", pk=pk)
    else:
        messages.success(request, gettext("Возвращена на доработку"))
    return redirect("catalog:queue")
