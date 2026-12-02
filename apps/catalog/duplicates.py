import re
import unicodedata
from dataclasses import dataclass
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


def _ranked_matches(initiative):
    title = _words(initiative.title)
    description = _words(initiative.description)
    candidates = Initiative.objects.filter(status=Initiative.Status.PUBLISHED).exclude(pk=initiative.pk)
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
