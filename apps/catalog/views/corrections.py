from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from apps.ai.moderation import report_lines

from .. import corrections, services
from ..forms import CorrectionReviewForm, InitiativeCorrectionForm
from ..models import Initiative


def _published_for_review(pk, user):
    initiative = get_object_or_404(Initiative, pk=pk, status=Initiative.Status.PUBLISHED)
    if not (services.is_author(initiative, user) or services.can_moderate(user)):
        raise Http404
    return initiative


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def history(request, pk):
    initiative = _published_for_review(pk, request.user)
    can_request = services.is_author(initiative, request.user) and services.can_write(request.user)
    history_rows = list(initiative.corrections.only("status", "created_at"))
    pending = any(item.status == corrections.Status.PENDING for item in history_rows)
    form = None
    if request.method == "POST":
        if not can_request:
            raise PermissionDenied
        form = InitiativeCorrectionForm(request.POST)
        if form.is_valid():
            error = corrections.request_correction(pk, request.user, report=form.text_report, **form.cleaned_data)
            if not error:
                messages.success(request, gettext("Исправление отправлено на проверку."))
                return redirect("catalog:corrections", pk=pk)
            form.add_error(None, error)
    elif can_request and not pending:
        form = InitiativeCorrectionForm(initial=corrections.published_text(initiative))
    return render(request, "catalog/corrections.html", {
        "initiative_id": pk, "title": initiative.title, "history": history_rows,
        "form": form, "pending": pending,
    })


@login_required
@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def review(request, pk, correction_id):
    initiative = _published_for_review(pk, request.user)
    correction = get_object_or_404(initiative.corrections, pk=correction_id)
    can_review = (services.can_moderate(request.user) and not services.is_author(initiative, request.user)
                  and correction.author_id != request.user.pk)
    form = None
    if request.method == "POST":
        if not can_review:
            raise PermissionDenied
        form = CorrectionReviewForm(request.POST)
        if form.is_valid():
            error = corrections.review_correction(pk, correction_id, request.user, **form.cleaned_data)
            if error:
                messages.error(request, error)
            else:
                messages.success(request, gettext("Решение по исправлению сохранено."))
            return redirect("catalog:correction_review", pk=pk, correction_id=correction_id)
    pending = correction.status == corrections.Status.PENDING
    if form is None and can_review and pending:
        form = CorrectionReviewForm()
    changes = [
        (InitiativeCorrectionForm.base_fields[field].label, correction.before[field], correction.proposed[field])
        for field in corrections.TEXT_FIELDS if correction.before[field] != correction.proposed[field]
    ]
    return render(request, "catalog/correction_review.html", {
        "initiative_id": pk, "correction": correction, "changes": changes, "form": form,
        "text_review": report_lines(correction.text_report) if can_review else [],
        "approval_paused": can_review and pending and corrections.has_protected_vote(pk),
    })
