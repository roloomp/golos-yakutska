from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from config.errors import error_response

from .. import comments, services
from ..detail import detail_context, detail_items, discussion_query, discussion_url
from ..forms import (
    CommentReportForm,
    EditCommentForm,
    NewCommentForm,
    ReviewCommentForm,
    ReviewCommentReportForm,
)
from ..models import CommentReport, Initiative

Status = Initiative.Status


@login_required
@sensitive_post_parameters()
@never_cache
@require_POST
def comment(request, pk):
    if not services.can_write(request.user):
        raise PermissionDenied
    form = NewCommentForm(request.POST)
    valid = form.is_valid()
    items = Initiative.objects.only("pk") if valid else detail_items()
    idea = get_object_or_404(items, pk=pk, status=Status.PUBLISHED)
    if not valid:
        return render(
            request, "catalog/detail.html", detail_context(request, idea, comment_form=form), status=400,
        )
    comments.add_comment(idea, request.user, form.cleaned_data["text"], form.cleaned_data["submission_id"],
                         report=form.text_report)
    messages.success(request, gettext("Комментарий отправлен на модерацию."))
    return redirect(discussion_url(pk, discussion_query(request)))


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def edit_comment(request, pk, comment_id):
    query = discussion_query(request)
    back_url = discussion_url(pk, query)
    status = 200
    if request.method == "POST":
        form = EditCommentForm(request.POST)
        result = comments.edit_comment(pk, comment_id, request.user, form)
        if result == comments.EDIT_UNCHANGED:
            return redirect(back_url)
        if result == comments.EDIT_CONFLICT:
            messages.error(request, gettext("Комментарий уже изменён. Проверьте текущий текст перед редактированием."))
            return redirect(reverse("catalog:edit_comment", args=[pk, comment_id], query=query))
        if result == comments.EDIT_SAVED:
            messages.success(request, gettext("Изменённый комментарий отправлен на модерацию."))
            return redirect(back_url)
        status = 400
    else:
        item = comments.manageable_comment(pk, comment_id, request.user)
        form = EditCommentForm(initial={
            "text": item.text, "revision": item.edited_at.isoformat() if item.edited_at else "",
        })
    return render(request, "catalog/comment_edit.html", {"form": form, "back_url": back_url}, status=status)


@login_required
@never_cache
@require_POST
def delete_comment(request, pk, comment_id):
    comments.delete_comment(pk, comment_id, request.user)
    messages.success(request, gettext("Комментарий удалён."))
    return redirect(discussion_url(pk, discussion_query(request)))


@login_required
@require_POST
def review_comment(request, pk):
    if not services.can_moderate(request.user):
        raise PermissionDenied
    form = ReviewCommentForm(request.POST)
    if not form.is_valid():
        return error_response(
            request, 400, message=gettext("Обновите очередь модерации и выберите решение по комментарию."),
        )
    comments.review_comment(pk, request.user, form.cleaned_data["action"], form.cleaned_data["revision"])
    messages.success(request, gettext("Решение по комментарию сохранено."))
    return redirect("catalog:queue")


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def report_comment(request, pk, comment_id):
    if not services.can_write(request.user):
        raise PermissionDenied
    back_url = discussion_url(pk, discussion_query(request))
    form = CommentReportForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        created = comments.report_comment(pk, comment_id, request.user, form.cleaned_data["reason"])
        if created:
            messages.success(request, gettext("Жалоба отправлена модератору."))
        else:
            messages.info(request, gettext("Вы уже отправили жалобу на этот комментарий."))
        return redirect(back_url)
    item = comments.reportable_comment(pk, comment_id)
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
        return error_response(request, 400, message=gettext("Обновите список жалоб и выберите решение по жалобе."))
    if comments.review_report(pk, request.user, form.cleaned_data["status"]):
        messages.success(request, gettext("Решение по жалобе сохранено."))
    else:
        messages.info(request, gettext("Эта жалоба уже рассмотрена."))
    return redirect("catalog:comment_reports")
