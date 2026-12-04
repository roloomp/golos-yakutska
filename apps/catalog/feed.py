from django.db.models import (
    Count,
    Exists,
    F,
    Func,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Sum,
    TextField,
    Value,
)
from django.db.models.functions import Cast, Coalesce
from django.templatetags.static import static
from django.urls import reverse
from django.utils.translation import gettext

from apps.polls.models import Ballot, VotingOption, VotingRound
from apps.polls.services import open_rounds

from .models import Comment, Initiative, Photo, StatusEvent

# Editorial illustrations belong only to the corresponding fictional examples.
DEMO_PHOTOS = {
    "lermontova": "evening-yard.webp",
    "poyarkova": "square.webp",
    "naberezhnaya": "old-town.webp",
    "markha": "bus-stop.webp",
    "gagarina": "city-at-dusk.webp",
}

CITY_COVERS = (
    "yakutsk-lenin-square.webp",
    "yakutsk-prospekt-lenina.webp",
    "yakutsk-microdistrict-203.webp",
)


# PostgreSQL with locale C does not fold Cyrillic case.
SEARCH_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯҔҤӨҺҮ"
SEARCH_LOWER = SEARCH_UPPER.lower()


def _search_text(field):
    return Func(
        field, Value(SEARCH_UPPER), Value(SEARCH_LOWER), function="TRANSLATE",
        output_field=TextField(),
    )


def search_initiatives(items, query):
    if not query:
        return items
    query = query.lower()
    return items.alias(
        search_title=_search_text("title"), search_description=_search_text("description"),
        search_address=_search_text("address"),
    ).filter(
        Q(search_title__contains=query) | Q(search_description__contains=query) | Q(search_address__contains=query)
    )


def catalog_query(request):
    return {
        key: request.GET[key]
        for key, limit in (
            ("q", 200), ("territory", 48), ("topic", 48), ("kind", 7), ("voting", 12), ("sort", 12), ("page", 12),
        )
        if key in request.GET and len(request.GET[key]) <= limit
    }


def order_catalog(rows, sort):
    newest = F("catalog_date").desc(nulls_last=True)
    if sort == "oldest":
        return rows.order_by(F("catalog_date").asc(nulls_last=True), "pk")
    if sort == "votes":
        # Read the same frozen tally as the public results, independently of comments.
        option_count = Cast(
            Func("round__published_counts", Cast("pk", TextField()), function="jsonb_extract_path_text"),
            IntegerField(),
        )
        totals = VotingOption.objects.filter(
            round__ballot__initiative_id=OuterRef("pk"), round__state=VotingRound.State.RESULTS_PUBLISHED,
        ).order_by().values("round__ballot__initiative_id").annotate(total=Sum(option_count)).values("total")
        return rows.alias(vote_total=Coalesce(Subquery(totals), 0)).order_by("-vote_total", newest, "-pk")
    return rows.order_by(newest, "-pk")


def card_rows(items):
    publication = StatusEvent.objects.filter(
        initiative_id=OuterRef("pk"), next_status=Initiative.Status.PUBLISHED,
    ).order_by("created_at", "pk")
    photo = Photo.objects.filter(initiative_id=OuterRef("pk"), approved=True).order_by("pk")
    approved_comments = Comment.objects.filter(
        initiative_id=OuterRef("pk"), state=Comment.State.APPROVED,
    ).values("initiative_id").annotate(total=Count("pk"))
    return items.annotate(
        catalog_date=Coalesce(Subquery(publication.values("created_at")[:1]), "created_at"),
        cover_id=Subquery(photo.values("pk")[:1]),
        comment_count=Coalesce(Subquery(approved_comments.values("total")), 0),
        voting=Exists(open_rounds().filter(ballot__initiative_id=OuterRef("pk"))),
    ).values("id", "title", "description", "address", "territory__name", "catalog_date", "kind",
             "author__display_name", "author_id", "category__name", "demo_slug", "cover_id", "comment_count", "voting")


def city_photo(initiative_id):
    return static("city/" + CITY_COVERS[initiative_id % len(CITY_COVERS)])


def decorate_card(item):
    slug = item.pop("demo_slug")
    item["is_demo"] = bool(slug)
    author_id = item.pop("author_id")
    item["author"] = item.pop("author__display_name") or gettext("Житель №%(id)s") % {"id": author_id}
    if item["territory__name"]:
        item["territory__name"] = gettext(item["territory__name"])
    item["author_url"] = reverse("accounts:public_profile", args=[author_id])
    category = item.pop("category__name")
    item["kind_label"] = Initiative.Kind(item["kind"]).label if item["kind"] else ""
    item["category"] = gettext(category) if category else gettext("Без категории")
    if item["cover_id"]:
        item["cover"] = reverse("catalog:photo", args=[item["cover_id"]])
    else:
        item["cover"] = city_photo(item["id"])
    return item


def personal_rows(items):
    return items.annotate(
        voting=Exists(open_rounds().filter(ballot__initiative_id=OuterRef("pk"))),
    ).values("id", "title", "status", "voting")


def spotlight_round():
    return open_rounds().exclude(ballot__kind=Ballot.Kind.LOCAL).order_by(
        "ends_at",
    ).values("id", "ballot__question", "ends_at").first()
