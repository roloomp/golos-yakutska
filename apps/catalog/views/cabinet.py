from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from config.errors import error_response

from .. import services
from ..feed import catalog_query, personal_rows
from ..models import Initiative

Status = Initiative.Status


@login_required
@never_cache
@require_GET
def mine(request):
    groups = {status: [] for status in Status}
    for item in personal_rows(Initiative.objects.filter(author=request.user).order_by("-pk")):
        groups[item["status"]].append(item)
    return render(request, "catalog/personal.html", {
        "heading": gettext("Мои инициативы"),
        "groups": [(status.label, groups[status]) for status in (
            Status.IN_MODERATION, Status.PUBLISHED, Status.NEEDS_REVISION, Status.DRAFT,
        ) if groups[status]],
        "can_create": services.can_write(request.user),
    })


@login_required
@never_cache
@require_GET
def favorites(request):
    items = Initiative.objects.filter(
        status=Status.PUBLISHED, favorites__account=request.user,
    ).order_by("-favorites__pk")
    return render(request, "catalog/personal.html", {
        "heading": gettext("Избранное"), "favorite_list": True, "items": personal_rows(items),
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
        return error_response(request, 400, message=gettext("Откройте инициативу и повторите действие с избранным."))
    services.set_favorite(pk, request.user, action)
    if request.POST.get("source") == "favorites":
        return redirect("catalog:favorites")
    target = reverse("catalog:detail", args=[pk])
    params = urlencode(catalog_query(request))
    return redirect(f"{target}?{params}" if params else target)
