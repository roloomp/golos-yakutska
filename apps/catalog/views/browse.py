from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.core.paginator import Paginator
from django.db.models import OuterRef, Subquery
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .. import services
from ..detail import detail_context, detail_items, moderator_access
from ..feed import card_rows, catalog_query, decorate_card, order_catalog, search_initiatives, spotlight_round
from ..filters import CatalogFilter
from ..models import Category, Initiative, Photo
from ..statistics import statistics_context

Status = Initiative.Status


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
    published = Initiative.objects.filter(status=Status.PUBLISHED, merged_into__isnull=True)
    items = form.apply(published)
    if form.is_valid():
        items = search_initiatives(items, form.cleaned_data["q"])
        if category := form.cleaned_data["topic"]:
            items = items.filter(category=category)
        if kind := form.cleaned_data["kind"]:
            items = items.filter(kind=kind)
    else:
        items = items.none()
    params = catalog_query(request)
    rows = card_rows(items)
    if form.is_valid() and form.cleaned_data["voting"]:
        rows = rows.filter(voting=form.cleaned_data["voting"] == "open")
    rows = order_catalog(rows, form.cleaned_data.get("sort"))
    page = Paginator(rows, 20).get_page(params.pop("page", None))
    page.object_list = [decorate_card(row) for row in page.object_list]
    map_points = []
    map_enabled = bool(settings.YANDEX_TILES_API_KEY or settings.MAP_LOCAL_FALLBACK)
    if map_enabled:
        map_points = list(rows.filter(latitude__isnull=False, longitude__isnull=False).values(
            "id", "title", "latitude", "longitude",
        ))
        for point in map_points:
            point["url"] = reverse("catalog:detail", args=[point["id"]])
    detail_params = {**params, "page": page.number} if page.number > 1 else params
    return render(request, "catalog/index.html", {
        "map_points": map_points, "map_enabled": map_enabled,
        "yandex_tiles_api_key": settings.YANDEX_TILES_API_KEY, "map_local_fallback": settings.MAP_LOCAL_FALLBACK,
        "categories": Category.objects.values_list("slug", "name"),
        "spotlight": spotlight_round(),
        "write_enabled": settings.CATALOG_WRITE_ENABLED,
        "form": form, "page": page, "has_published": bool(page.paginator.count) or published.exists(),
        "query_string": urlencode(params), "detail_query": urlencode(detail_params),
        "can_create": services.can_write(request.user),
        "can_moderate": services.can_moderate(request.user),
    })


@never_cache
@require_GET
def detail(request, pk):
    items = detail_items()
    if services.can_moderate(request.user):
        items = items.annotate(submission_id=Subquery(services.submission_events(OuterRef("pk")).values("pk")[:1]))
    initiative = get_object_or_404(items, pk=pk)
    return render(request, "catalog/detail.html", detail_context(request, initiative))


@never_cache
@require_GET
def comment_detail(request, pk, comment_id):
    initiative = get_object_or_404(detail_items(), pk=pk, status=Status.PUBLISHED)
    return render(request, "catalog/detail.html", detail_context(request, initiative, comment_id=comment_id))


@require_GET
@never_cache
def photo(request, pk):
    item = get_object_or_404(Photo.objects.select_related("initiative"), pk=pk)
    idea = item.initiative
    if not (item.approved and idea.status == Status.PUBLISHED or services.is_author(idea, request.user)
            or (idea.status != Status.PUBLISHED and moderator_access(idea, request.user))):
        raise Http404
    return HttpResponse(
        bytes(item.image), content_type="image/jpeg",
        headers={"Cross-Origin-Resource-Policy": "same-origin"},
    )
