from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone

from apps.polls.models import VotingRound
from apps.polls.services import public_rounds

from .models import Comment, Initiative, Photo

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


def card_rows(items):
    photo = Photo.objects.filter(initiative_id=OuterRef("pk"), approved=True).order_by("pk")
    return items.annotate(
        cover_id=Subquery(photo.values("pk")[:1]),
        comment_count=Count("comments", filter=Q(comments__state=Comment.State.APPROVED)),
        voting=Exists(open_polls().filter(ballot__initiative_id=OuterRef("pk"))),
    ).values("id", "title", "description", "address", "territory__name", "created_at",
             "author__display_name", "author_id", "topic", "demo_slug", "cover_id", "comment_count", "voting")


def decorate_card(item):
    slug = item.pop("demo_slug")
    author_id = item.pop("author_id")
    item["author"] = item.pop("author__display_name") or f"Житель №{author_id}"
    item["category"] = dict(Initiative.Topic.choices).get(item["topic"], "Городская среда")
    item["cover"] = ""
    if item["cover_id"]:
        item["cover"] = reverse("catalog:photo", args=[item["cover_id"]])
    elif slug in DEMO_PHOTOS:
        item["cover"] = static("city/" + DEMO_PHOTOS[slug])
    return item
