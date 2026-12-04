import logging

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q, Value
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone

from config.audit import log_committed, log_event

from . import services
from .models import Comment, CommentReport, Initiative

Status = Initiative.Status
EDIT_INVALID = "EDIT_INVALID"
EDIT_UNCHANGED = "EDIT_UNCHANGED"
EDIT_CONFLICT = "EDIT_CONFLICT"
EDIT_SAVED = "EDIT_SAVED"


def comment_page(initiative, user, query, comment_id=None):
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
        "published": item.state == Comment.State.APPROVED,
        "can_manage": services.can_manage_comment(item, user),
        "can_report": item.state == Comment.State.APPROVED and services.can_write(user),
    } for item in page.object_list]
    return page


def add_comment(initiative, author, text, submission_id=None, *, report=None):
    if submission_id:
        Comment.objects.get_or_create(
            initiative=initiative, author=author, submission_id=submission_id,
            defaults={"text": text, "text_report": report or {}},
        )
    else:
        Comment.objects.create(initiative=initiative, author=author, text=text, text_report=report or {})


def manageable_comment(pk, comment_id, user, *, lock=False):
    items = Comment.objects.filter(initiative_id=pk, initiative__status=Status.PUBLISHED)
    if lock:
        items = items.select_for_update(of=("self",))
    item = get_object_or_404(items, pk=comment_id)
    if not services.can_manage_comment(item, user):
        log_event(
            "permission_denied", user_id=user.pk, object_type="comment", object_id=item.pk,
            status_code=404, level=logging.WARNING,
        )
        raise Http404
    return item


def edit_comment(pk, comment_id, user, form):
    with transaction.atomic():
        item = manageable_comment(pk, comment_id, user, lock=True)
        if not form.is_valid():
            return EDIT_INVALID
        if form.cleaned_data["text"] == item.text:
            return EDIT_UNCHANGED
        if form.cleaned_data["revision"] != item.edited_at:
            return EDIT_CONFLICT
        if item.state == Comment.State.APPROVED and item.published_at is None:
            item.published_at = item.created_at
        item.text_report = form.text_report
        item.text = form.cleaned_data["text"]
        item.edited_at = timezone.now()
        item.state = Comment.State.PENDING
        item.save(update_fields=["text", "text_report", "edited_at", "state", "published_at"])
        return EDIT_SAVED


def delete_comment(pk, comment_id, user):
    with transaction.atomic():
        item = manageable_comment(pk, comment_id, user, lock=True)
        item.delete()


def review_comment(pk, moderator, action, revision):
    items = Comment.objects.filter(
        pk=pk, state=Comment.State.PENDING, edited_at=revision,
        initiative__status=Status.PUBLISHED,
    ).exclude(author=moderator)
    status = Comment.State.APPROVED if action == "publish" else Comment.State.REJECTED
    if status == Comment.State.APPROVED:
        changed = items.update(
            state=status, published_at=Coalesce("published_at", Value(timezone.now())),
        )
    else:
        changed = items.update(state=status)
    if not changed:
        raise Http404
    log_committed(
        "comment.moderated", user_id=moderator.pk, object_type="comment", object_id=pk,
        previous_status=Comment.State.PENDING, status=status,
    )


def _reportable(pk, comment_id):
    return Comment.objects.filter(
        pk=comment_id, initiative_id=pk, initiative__status=Status.PUBLISHED, state=Comment.State.APPROVED,
    )


def reportable_comment(pk, comment_id):
    return get_object_or_404(_reportable(pk, comment_id))


def report_comment(pk, comment_id, reporter, reason):
    with transaction.atomic():
        item = get_object_or_404(_reportable(pk, comment_id).select_for_update(of=("self",)))
        _, created = CommentReport.objects.get_or_create(
            comment=item, reporter=reporter,
            defaults={"initiative_id": pk, "reason": reason},
        )
    return created


def review_report(pk, reviewer, status):
    report = get_object_or_404(CommentReport.objects.only("pk"), pk=pk)
    changed = CommentReport.objects.filter(pk=report.pk, status=CommentReport.Status.PENDING).update(
        status=status, reviewed_at=timezone.now(), reviewer=reviewer,
    )
    if changed:
        log_committed(
            "comment_report.moderated", user_id=reviewer.pk, object_type="comment_report", object_id=report.pk,
            previous_status=CommentReport.Status.PENDING, status=status,
        )
    return bool(changed)
