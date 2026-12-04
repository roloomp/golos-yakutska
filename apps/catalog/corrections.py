from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext

from apps.polls.models import VotingRound
from config.audit import log_committed

from . import services
from .models import Initiative, InitiativeCorrection

TEXT_FIELDS = ("title", "description", "solution")
Status = InitiativeCorrection.Status


def published_text(initiative):
    return {field: getattr(initiative, field) for field in TEXT_FIELDS}


def has_protected_vote(initiative_id):
    return VotingRound.objects.filter(
        ballot__initiative_id=initiative_id, state__in=(VotingRound.State.SCHEDULED, VotingRound.State.OPEN),
        ends_at__gt=timezone.now(),
    ).exists()


@transaction.atomic
def request_correction(pk, user, *, title, description, solution, reason, report=None):
    if not services.can_write(user):
        raise PermissionDenied
    initiative = services.locked_initiative(pk)
    services.require_author(initiative, user)
    if initiative.status != Initiative.Status.PUBLISHED:
        raise Http404
    before = published_text(initiative)
    proposed = {"title": title, "description": description, "solution": solution}
    if before == proposed:
        return gettext("Измените название, описание или предлагаемое решение.")
    if initiative.corrections.filter(status=Status.PENDING).exists():
        return gettext("У этой инициативы уже есть исправление на проверке.")
    correction = initiative.corrections.create(author=user, before=before, proposed=proposed, reason=reason,
                                               text_report=report or {})
    log_committed(
        "initiative_correction.requested", user_id=user.pk, object_type="initiative_correction",
        object_id=correction.pk, status=correction.status,
    )
    return None


@transaction.atomic
def review_correction(pk, correction_id, moderator, *, action, reason):
    if not services.can_moderate(moderator):
        raise PermissionDenied
    # Scheduling takes the same initiative lock before changing the round state.
    initiative = services.locked_initiative(pk)
    if initiative.status != Initiative.Status.PUBLISHED:
        raise Http404
    correction = get_object_or_404(initiative.corrections, pk=correction_id)
    if services.is_author(initiative, moderator) or correction.author_id == moderator.pk:
        raise PermissionDenied
    if correction.status != Status.PENDING:
        return gettext("Исправление уже рассмотрено.")
    if action == "approve":
        if has_protected_vote(pk):
            return gettext("Исправление можно опубликовать после окончания всех назначенных или открытых туров.")
        if published_text(initiative) != correction.before:
            return gettext("Текст инициативы изменился после подачи заявки. Запросите новое исправление.")
        for field in TEXT_FIELDS:
            setattr(initiative, field, correction.proposed[field])
        initiative.text_report = correction.text_report
        initiative.save(update_fields=(*TEXT_FIELDS, "text_report"))
        correction.status = Status.APPROVED
    elif action == "reject" and reason.strip():
        correction.status = Status.REJECTED
    else:
        return gettext("Выберите решение и укажите причину отклонения.")
    correction.reviewer = moderator
    correction.review_reason = reason.strip()
    correction.reviewed_at = timezone.now()
    correction.save(update_fields=("status", "reviewer", "review_reason", "reviewed_at"))
    log_committed(
        "initiative_correction.reviewed", user_id=moderator.pk, object_type="initiative_correction",
        object_id=correction.pk, previous_status=Status.PENDING, status=correction.status,
    )
    return None
