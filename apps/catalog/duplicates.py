import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from heapq import nlargest

from .models import Initiative

MAX_MATCHES = 3


@dataclass(frozen=True)
class SimilarInitiative:
    pk: int
    title: str


def _words(text):
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    return set(re.findall(r"[^\W_]+", normalized))


def _overlap(first, second):
    union = first | second
    return len(first & second) / len(union) if union else 0


def nearby_local(initiative):
    if not initiative.category_id or not initiative.territory_id or initiative.latitude is None:
        return Initiative.objects.none()
    distance = Decimal("0.002")
    return Initiative.objects.filter(
        status=Initiative.Status.PUBLISHED, kind=Initiative.Kind.LOCAL, merged_into__isnull=True,
        category_id=initiative.category_id, territory_id=initiative.territory_id,
        latitude__range=(initiative.latitude - distance, initiative.latitude + distance),
        longitude__range=(initiative.longitude - distance, initiative.longitude + distance),
    ).exclude(pk=initiative.pk)


def _ranked_matches(initiative):
    title = _words(initiative.title)
    description = _words(initiative.description)
    if initiative.kind == Initiative.Kind.LOCAL:
        candidates = nearby_local(initiative)
    else:
        candidates = Initiative.objects.filter(status=Initiative.Status.PUBLISHED).exclude(pk=initiative.pk)
        if initiative.kind:
            candidates = candidates.filter(kind__in=("", initiative.kind))
    for pk, candidate_title, candidate_description in candidates.order_by().values_list(
        "pk", "title", "description",
    ).iterator():
        title_score = _overlap(title, _words(candidate_title))
        description_score = _overlap(description, _words(candidate_description))
        if ((title_score >= 2 / 3 and description_score >= 0.5)
                or (len(description) >= 5 and description_score >= 0.8)):
            yield (title_score + description_score, pk, candidate_title)


def similar_initiatives(initiative):
    return tuple(
        SimilarInitiative(pk, title) for _, pk, title in nlargest(MAX_MATCHES, _ranked_matches(initiative))
    )
