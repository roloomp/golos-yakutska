import logging
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext

from apps.accounts.models import Role
from apps.accounts.notifications import notify_initiative_status
from apps.polls.notifications import sync_favorite_notifications
from config.audit import log_committed, log_event

from .duplicates import SimilarInitiative, similar_initiatives
from .models import Favorite, Initiative, Photo, StatusEvent

Status = Initiative.Status
EDITABLE = (Status.DRAFT, Status.NEEDS_REVISION)


@dataclass(frozen=True)
class SubmissionWarning:
    matches: tuple[SimilarInitiative, ...]
    confirmation: str


def can_write(user):
    return settings.CATALOG_WRITE_ENABLED and user.is_authenticated and user.is_active


def can_moderate(user):
    return can_write(user) and user.role == Role.MODERATOR


def can_manage_comment(comment, user):
    return can_write(user) and (is_author(comment, user) or can_moderate(user))


def is_author(initiative, user):
    return user.is_authenticated and initiative.author_id == user.pk


def require_author(initiative, user):
    if not is_author(initiative, user):
        log_event(
            "permission_denied", user_id=user.pk, object_type="initiative", object_id=initiative.pk,
            status_code=404, level=logging.WARNING,
        )
        raise Http404


def locked_initiative(pk):
    return get_object_or_404(Initiative.objects.select_for_update(), pk=pk)


def submission_events(initiative_id):
    return StatusEvent.objects.filter(
        initiative_id=initiative_id, next_status=Status.IN_MODERATION,
    ).order_by("-created_at", "-pk")


def submission_warning(initiative):
    matches = similar_initiatives(initiative)
    if not matches:
        return None
    revision = submission_events(initiative.pk).values_list("pk", flat=True).first()
    fingerprint = (initiative.pk, initiative.author_id, revision, initiative.title, initiative.description, matches)
    confirmation = salted_hmac("catalog.submit.similar", repr(fingerprint), algorithm="sha256").hexdigest()
    return SubmissionWarning(matches, confirmation)


@transaction.atomic
def submit(pk, user, *, confirmation=""):
    if not can_write(user):
        raise PermissionDenied
    initiative = locked_initiative(pk)
    require_author(initiative, user)
    if initiative.status not in EDITABLE:
        return gettext("Отправить на модерацию можно только черновик или исправленную инициативу.")
    if initiative.territory_id is None or initiative.latitude is None or initiative.longitude is None:
        return gettext("Перед отправкой укажите территорию и координаты объекта.")
    warning = submission_warning(initiative)
    if warning and not constant_time_compare(warning.confirmation, confirmation):
        return warning
    _record_transition(initiative, user, Status.IN_MODERATION)
    return None


@transaction.atomic
def moderate(pk, moderator, action, reason, *, submission_id=...):
    if not can_moderate(moderator):
        raise PermissionDenied
    initiative = locked_initiative(pk)
    if is_author(initiative, moderator):
        raise PermissionDenied
    if initiative.status != Status.IN_MODERATION:
        return gettext("Инициатива уже вышла из модерации.")
    if submission_id is not ...:
        current = submission_events(pk).values_list("pk", flat=True).first()
        if submission_id != current:
            return gettext(
                "Данные о подаче изменились. Откройте инициативу из очереди, чтобы проверить актуальную версию."
            )
    if action == "publish":
        initiative.photos.update(approved=True)
        _record_transition(initiative, moderator, Status.PUBLISHED, reason.strip())
    elif action == "return" and reason.strip():
        _record_transition(initiative, moderator, Status.NEEDS_REVISION, reason.strip())
    else:
        return gettext("Выберите действие и укажите причину возврата.")
    return None


def save_initiative(form, initiative, user):
    creating = initiative.pk is None
    initiative.save()
    if creating:
        log_committed(
            "initiative.created", user_id=user.pk, object_type="initiative", object_id=initiative.pk,
            status=initiative.status,
        )
    if remove := form.cleaned_data.get("remove_photos"):
        initiative.photos.filter(pk__in=remove).delete()
    Photo.objects.bulk_create(Photo(initiative=initiative, image=data) for data in form.cleaned_data["photos"])


def set_favorite(pk, user, action):
    with transaction.atomic():
        if action == "add":
            initiative = locked_initiative(pk)
            if initiative.status != Status.PUBLISHED:
                raise Http404
            _, changed = Favorite.objects.get_or_create(account=user, initiative=initiative)
        else:
            initiative = Initiative.objects.select_for_update().filter(pk=pk).first()
            changed, _ = Favorite.objects.filter(account=user, initiative_id=pk).delete()
        if changed:
            sync_favorite_notifications(initiative, user.pk, added=action == "add")


def _record_transition(initiative, actor, next_status, reason=""):
    event = StatusEvent.objects.create(
        initiative=initiative, actor=actor, previous_status=initiative.status,
        next_status=next_status, reason=reason,
    )
    initiative.status = next_status
    initiative.save(update_fields=["status"])
    notify_initiative_status(event, initiative.author_id)
    log_committed(
        "initiative.status_changed", user_id=actor.pk, object_type="initiative", object_id=initiative.pk,
        previous_status=event.previous_status, status=event.next_status,
    )
