from django.db.models import F, OuterRef, Subquery, Value
from django.db.models.functions import Coalesce

from apps.catalog.models import Comment, Initiative, StatusEvent


def public_contributions(author_id):
    initiatives = Initiative.objects.filter(author_id=author_id, status=Initiative.Status.PUBLISHED)
    comments = Comment.objects.filter(
        author_id=author_id, state=Comment.State.APPROVED, initiative__status=Initiative.Status.PUBLISHED,
    )
    return initiatives, comments


def public_activity(initiatives, comments):
    publication = StatusEvent.objects.filter(
        initiative_id=OuterRef("pk"), next_status=Initiative.Status.PUBLISHED,
    ).order_by("-created_at", "-pk")
    fields = ("date", "kind", "id", "target_id", "title")
    publications = initiatives.values("id", "title").annotate(
        date=Coalesce(Subquery(publication.values("created_at")[:1]), "created_at"),
        kind=Value("initiative"), target_id=F("pk"),
    ).values(*fields)
    discussion = comments.annotate(
        date=Coalesce("published_at", "created_at"),
        kind=Value("comment"), target_id=F("initiative_id"), title=F("initiative__title"),
    ).values(*fields)
    return publications.union(discussion, all=True).order_by(F("date").desc(nulls_last=True), "kind", "-id")
