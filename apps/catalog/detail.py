from urllib.parse import urlencode

from django.conf import settings
from django.http import Http404, QueryDict
from django.urls import reverse
from django.utils.translation import gettext

from apps.ai.moderation import report_lines
from apps.polls.presentation import round_context, with_round_activity
from apps.polls.services import is_organizer, public_rounds
from apps.surveys.models import Survey

from . import services
from .comments import comment_page
from .duplicates import nearby_local, similar_initiatives
from .feed import DEMO_PHOTOS, catalog_query, city_photo
from .forms import ModerationForm, NewCommentForm
from .models import Favorite, Initiative

Status = Initiative.Status


def moderator_access(initiative, user):
    return (initiative.status != Status.DRAFT and services.can_moderate(user)
            and not services.is_author(initiative, user))


def moderation_history(initiative, moderator):
    actions = {
        (Status.DRAFT, Status.IN_MODERATION): gettext("Отправлена на модерацию"),
        (Status.NEEDS_REVISION, Status.IN_MODERATION): gettext("Повторно отправлена на модерацию"),
        (Status.IN_MODERATION, Status.NEEDS_REVISION): gettext("Возвращена на доработку"),
        (Status.IN_MODERATION, Status.PUBLISHED): gettext("Опубликована"),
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


def discussion_query(request):
    params = catalog_query(request)
    if request.GET.get("comments_sort") == "oldest":
        params["comments_sort"] = "oldest"
    page = request.GET.get("comments_page", "")
    if page and len(page) <= 12:
        params["comments_page"] = page
    return QueryDict(urlencode(params))


def discussion_url(pk, query):
    return reverse("catalog:detail", args=[pk], query=query, fragment="discussion")


def detail_context(request, initiative, *, moderation_form=None, comment_form=None, comment_id=None):
    owner = services.is_author(initiative, request.user)
    moderator = moderator_access(initiative, request.user)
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
    events = moderation_history(initiative, moderator) if owner or moderator else []
    photos = initiative.photos.order_by("pk")
    if not (owner or (moderator and not published)):
        photos = photos.filter(approved=True)
    photo_ids = list(photos.values_list("pk", flat=True))
    query = discussion_query(request)
    comments = comment_page(initiative, request.user, query, comment_id) if published else None
    if comment_id is not None and not comments:
        raise Http404
    can_favorite = published and services.can_write(request.user)
    favorite_saved = can_favorite and Favorite.objects.filter(account=request.user, initiative=initiative).exists()
    params = urlencode(catalog_query(request))
    back_url = reverse("catalog:index")
    if params:
        back_url += "?" + params
    map_point = initiative.latitude is not None and initiative.longitude is not None
    map_url = ""
    if map_point:
        coordinates = f"{initiative.longitude},{initiative.latitude}"
        map_url = "https://yandex.ru/maps/?" + urlencode({"ll": coordinates, "pt": coordinates, "z": 16})
    elif initiative.address:
        map_url = "https://yandex.ru/maps/?" + urlencode({"text": f"Якутск, {initiative.address}"})
    merge_candidates = ()
    if moderator and published and initiative.kind == Initiative.Kind.LOCAL and not initiative.merged_into_id:
        suggested = {match.pk for match in similar_initiatives(initiative)}
        nearby = nearby_local(initiative).order_by("title").values("id", "title", "address")
        merge_candidates = sorted(nearby, key=lambda item: item["id"] not in suggested)
    contest_entries = ()
    if initiative.kind == Initiative.Kind.CONTEST and published:
        entries = initiative.contest_entries.select_related("cycle__ballot").order_by("-pk")
        contest_entries = entries if owner or moderator else entries.filter(admitted=True)
    return {
        "id": initiative.pk, "title": initiative.title, "description": initiative.description,
        "address": initiative.address, "solution": initiative.solution, "author": initiative.author.public_name,
        "author_url": reverse("accounts:public_profile", args=[initiative.author_id]) if published else "",
        "created": initiative.created_at, "photos": photo_ids,
        "city_photo": city_photo(initiative.pk) if not photo_ids else None,
        "is_demo": bool(initiative.demo_slug),
        "demo_photo": DEMO_PHOTOS.get(initiative.demo_slug), "concept": initiative.demo_slug == "lermontova",
        "comments": comments, "comment_form": comment_form or NewCommentForm(),
        "discussion_query": query,
        "focused_comment": comment_id,
        "discussion_url": discussion_url(initiative.pk, query),
        "can_comment": services.can_write(request.user), "write_enabled": settings.CATALOG_WRITE_ENABLED,
        "category": initiative.category.name if initiative.category_id else "", "citywide": initiative.citywide,
        "initiative_kind": initiative.get_kind_display() if initiative.kind else "",
        "merged_into": initiative.merged_into_id,
        "can_classify": moderator and published and not initiative.kind,
        "kind_choices": Initiative.Kind.choices,
        "merge_candidates": merge_candidates,
        "contest_entries": contest_entries,
        "can_apply_to_contest": owner and published and initiative.kind == Initiative.Kind.CONTEST
        and services.can_write(request.user),
        "territory": initiative.territory.name if initiative.territory_id else "",
        "latitude": initiative.latitude, "longitude": initiative.longitude,
        "map_enabled": bool(settings.YANDEX_TILES_API_KEY or settings.MAP_LOCAL_FALLBACK),
        "map_local_fallback": settings.MAP_LOCAL_FALLBACK,
        "map_point": map_point, "map_url": map_url, "yandex_tiles_api_key": settings.YANDEX_TILES_API_KEY,
        "state": initiative.status, "state_label": initiative.get_status_display(),
        "can_favorite": can_favorite,
        "favorite_saved": favorite_saved,
        "favorite_query": params,
        "can_edit": owner and services.can_write(request.user) and initiative.status in services.EDITABLE,
        "can_view_corrections": published and (owner or moderator),
        "moderation_form": (
            moderation_form or ModerationForm(initial={
                "submission_id": initiative.submission_id, "kind": initiative.kind,
            })
            if can_review else None
        ),
        "moderator_view": moderator,
        "text_review": report_lines(initiative.text_report) if can_review else [],
        "can_create_survey": published and is_organizer(request.user),
        "surveys": (
            Survey.objects.filter(initiative=initiative).order_by("-pk").values("id", "purpose")
            if published else []
        ),
        "events": events, "rounds": rounds, "back_url": back_url,
    }


def detail_items():
    return Initiative.objects.select_related("author", "territory", "category").only(
        "author__display_name", "territory__name", "category__name", "title", "description",
        "address", "solution", "created_at", "demo_slug", "citywide", "latitude", "longitude", "status", "kind",
        "merged_into_id", "text_report",
    )
