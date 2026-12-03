from collections import Counter

from django.db.models import Count, Q
from django.db.models.functions import Coalesce
from django.utils.translation import gettext

from apps.polls.local import support_votes
from apps.polls.models import Ballot, Vote
from apps.polls.services import open_rounds, public_rounds

from .models import Initiative, Territory

CITYWIDE = object()


def _territory_key(row):
    return CITYWIDE if row["citywide"] else row["territory_id"]


def local_statistics():
    issues = Initiative.objects.filter(kind=Initiative.Kind.LOCAL, status=Initiative.Status.PUBLISHED)
    support = {
        row["problem"]: row["support"] for row in support_votes().annotate(
            problem=Coalesce("round__ballot__initiative__merged_into_id", "round__ballot__initiative_id"),
        ).values("problem").annotate(support=Count("account_id", distinct=True))
    }
    reports = {
        row["problem"]: row["reports"] for row in issues.annotate(
            problem=Coalesce("merged_into_id", "pk"),
        ).values("problem").annotate(reports=Count("pk"))
    }
    rows = [
        {**row, "votes": support.get(row["id"], 0), "reports": reports[row["id"]]}
        for row in issues.filter(merged_into__isnull=True).values("id", "title", "category__name", "territory__name")
    ]
    categories = Counter()
    territories = Counter()
    for row in rows:
        categories[row["category__name"] or gettext("Без категории")] += row["votes"]
        territories[row["territory__name"] or gettext("Без территории")] += row["reports"]
    return {
        "issues": sorted(rows, key=lambda row: (-row["votes"], -row["reports"], row["id"])),
        "frequent": sorted(rows, key=lambda row: (-row["reports"], -row["votes"], row["id"]))[:5],
        "categories": categories.most_common(), "territories": territories.most_common(),
    }


def statistics_context():
    statuses = Counter()
    initiatives_by_territory = Counter()
    for row in Initiative.objects.values("status", "territory_id", "citywide").annotate(count=Count("pk")):
        statuses[row["status"]] += row["count"]
        initiatives_by_territory[_territory_key(row)] += row["count"]

    rounds = public_rounds()
    round_counts = rounds.aggregate(
        rounds=Count("pk"),
        active_rounds=Count("pk", filter=Q(pk__in=open_rounds())),
    )
    votes = Vote.objects.filter(Q(round__in=rounds) | Q(round__ballot__kind=Ballot.Kind.LOCAL))
    participation = votes.aggregate(votes=Count("pk"), accounts=Count("account_id", distinct=True))
    votes_by_territory = Counter()
    for row in votes.annotate(
        territory_id=Coalesce("option__candidate__initiative__territory_id", "round__ballot__initiative__territory_id"),
        citywide=Coalesce("option__candidate__initiative__citywide", "round__ballot__initiative__citywide"),
    ).values("territory_id", "citywide").annotate(count=Count("pk")):
        votes_by_territory[_territory_key(row)] += row["count"]

    territories = list(Territory.objects.values_list("pk", "name"))
    territories.extend(((CITYWIDE, gettext("Общегородские")), (None, gettext("Без территории"))))
    territory_rows = [
        {"name": name, "initiatives": initiatives_by_territory[key], "votes": votes_by_territory[key]}
        for key, name in territories
        if initiatives_by_territory[key] or votes_by_territory[key]
    ]
    return {
        "initiative_total": sum(statuses.values()),
        "statuses": [{"label": label, "count": statuses[value]} for value, label in Initiative.Status.choices],
        "participation": {**round_counts, **participation},
        "territories": territory_rows,
        "max_territory_initiatives": max((row["initiatives"] for row in territory_rows), default=0),
        "max_territory_votes": max((row["votes"] for row in territory_rows), default=0),
        "local": local_statistics(),
    }
