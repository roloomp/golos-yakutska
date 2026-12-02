from django.db.models import Count, Exists, F, Func, IntegerField, OuterRef, Subquery, Sum, TextField
from django.db.models.functions import Cast, Coalesce
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone

from apps.polls.models import VotingOption, VotingRound
from apps.polls.services import public_rounds

from .models import Comment, Photo

# Editorial illustrations belong only to the corresponding fictional examples.
DEMO_PHOTOS = {
    "lermontova": "courtyard-before.webp",
    "poyarkova": "playground.webp",
    "naberezhnaya": "embankment.webp",
    "markha": "road.webp",
    "gagarina": "yard.webp",
}


def open_polls():
    now = timezone.now()
    return public_rounds().filter(
        state__in=(VotingRound.State.SCHEDULED, VotingRound.State.OPEN),
        starts_at__lte=now, ends_at__gt=now,
    )


def order_catalog(rows, sort):
    newest = F("created_at").desc(nulls_last=True)
    if sort == "oldest":
        return rows.order_by(F("created_at").asc(nulls_last=True), "pk")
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
    photo = Photo.objects.filter(initiative_id=OuterRef("pk"), approved=True).order_by("pk")
    approved_comments = Comment.objects.filter(
        initiative_id=OuterRef("pk"), state=Comment.State.APPROVED,
    ).values("initiative_id").annotate(total=Count("pk"))
    return items.annotate(
        cover_id=Subquery(photo.values("pk")[:1]),
        comment_count=Coalesce(Subquery(approved_comments.values("total")), 0),
        voting=Exists(open_polls().filter(ballot__initiative_id=OuterRef("pk"))),
    ).values("id", "title", "description", "address", "territory__name", "created_at",
             "author__display_name", "author_id", "category__name", "demo_slug", "cover_id", "comment_count", "voting")


def decorate_card(item):
    slug = item.pop("demo_slug")
    author_id = item.pop("author_id")
    item["author"] = item.pop("author__display_name") or f"Житель №{author_id}"
    item["author_url"] = reverse("accounts:public_profile", args=[author_id])
    item["category"] = item.pop("category__name") or "Без категории"
    item["cover"] = ""
    if item["cover_id"]:
        item["cover"] = reverse("catalog:photo", args=[item["cover_id"]])
    elif slug in DEMO_PHOTOS:
        item["cover"] = static("city/" + DEMO_PHOTOS[slug])
    return item
