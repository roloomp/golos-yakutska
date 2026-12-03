from datetime import timedelta
from decimal import Decimal
from typing import NamedTuple

from django.utils import timezone

from apps.accounts.models import User
from apps.polls import contests
from apps.polls.local import ensure_support_round
from apps.polls.models import Ballot, ContestCycle, ContestWinner, VotingOption, VotingRound

from .models import Category, Initiative, Territory


class Example(NamedTuple):
    slug: str
    category: str
    district: str
    place: str
    latitude: str
    longitude: str
    title: str
    problem: str
    solution: str


# Условные точки и ориентиры в пределах города для демонстрации интерфейса.
LOCAL = (
    Example("ice-stop", "transport", "avtodorozhny", "Подход к остановке в Автодорожном округе", "62.0152", "129.6948",
            "Убрать наледь на подходе к остановке", "После оттепели на дорожке скользко.",
            "Очистить дорожку от наледи и посыпать её песком."),
    Example("dark-walk", "light", "oktyabrsky", "Пешеходная дорожка в Октябрьском округе", "62.0369", "129.7291",
            "Заменить неработающий фонарь", "На коротком участке дорожки вечером темно.",
            "Проверить светильник и заменить неисправную лампу."),
    Example("bench-stop", "yards", "gagarinsky", "Площадка у остановки в Гагаринском округе", "62.0806", "129.7692",
            "Починить скамейку у остановки", "У скамейки разболталась одна из досок.",
            "Заменить повреждённую доску и проверить крепления."),
    Example("curb-step", "transport", "tsentralny", "Пешеходный переход в центре", "62.0351", "129.7428",
            "Исправить скол у съезда с тротуара", "Колесо коляски застревает на краю съезда.",
            "Выровнять повреждённый участок между тротуаром и переходом."),
    Example("path-snow", "spaces", "saisarsky", "Дорожка в Сайсарском округе", "62.0119", "129.7048",
            "Расчистить снег на прогулочной дорожке", "Из-за снежного вала проход сужается.",
            "Убрать вал и оставить свободную полосу для пешеходов."),
    Example("swing-fix", "play", "stroitelny", "Дворовая площадка в Строительном округе", "62.0224", "129.7079",
            "Починить сиденье качелей", "Одна из качелей остаётся без сиденья.",
            "Заменить сиденье и проверить подвес."),
    Example("waste-bin", "yards", "promyshlenny", "Дворовой проход в Промышленном округе", "62.0648", "129.7444",
            "Восстановить урну у дворовой дорожки", "Урна опрокидывается и мусор разносит ветром.",
            "Закрепить основание и заменить повреждённую крышку."),
    Example("crossing-mark", "transport", "markha", "Подход к переходу в Мархе", "62.0987", "129.7496",
            "Обновить разметку перехода", "Часть полос на переходе почти стёрлась.",
            "Нанести разметку заново после подготовки покрытия."),
    Example("handrail-fix", "spaces", "gubinsky", "Небольшая лестница в Губинском округе", "62.0478", "129.7601",
            "Укрепить поручень на лестнице", "Поручень шатается, когда на него опираются.",
            "Проверить крепления и восстановить опору."),
    Example("play-puddle", "play", "oktyabrsky", "Дворовая площадка в Октябрьском округе", "62.0324", "129.7228",
            "Убрать лужу у входа на площадку", "После дождя вода задерживается на входе.",
            "Выровнять покрытие на этом участке и дать воде сток."),
    Example("path-crack", "transport", "stroitelny", "Дворовая аллея в Строительном округе", "62.0273", "129.7104",
            "Заделать трещину на тротуаре", "Трещина мешает проходу с коляской.",
            "Заполнить трещину и проверить, что покрытие ровное."),
    Example("bin-overflow", "yards", "avtodorozhny", "Дворовая площадка в Автодорожном округе", "62.0181", "129.6991",
            "Убрать мусор вокруг контейнеров", "После ветра вокруг площадки остаются упаковки.",
            "Очистить прилегающий участок и проверить крепления крышек."),
)

CONTEST = (
    Example("park-loop", "spaces", "saisarsky", "Прогулочная зона у озера Сайсары", "62.0118", "129.7271",
            "Прогулочный маршрут у Сайсары", "Существующие отрезки прогулочных троп плохо связаны.",
            "Соединить их доступной дорожкой с местами отдыха и освещением."),
    Example("cycle-link", "transport", "tsentralny", "Участок маршрута в центре", "62.0292", "129.7396",
            "Веломаршрут через центральные кварталы", "У велосипедистов нет непрерывного маршрута между кварталами.",
            "Обустроить связанный маршрут с безопасными пересечениями."),
    Example("winter-square", "spaces", "stroitelny", "Площадка в Строительном округе", "62.0201", "129.7136",
            "Площадь для зимних встреч", "Зимой в районе мало доступных мест для встреч на улице.",
            "Обустроить площадку с освещением, укрытиями и местами отдыха."),
    Example("sports-yard", "play", "gagarinsky", "Спортивная зона в Гагаринском округе", "62.0854", "129.7678",
            "Открытый спортивный двор", "Подросткам и взрослым не хватает места для занятий рядом с домом.",
            "Создать площадку с тренажёрами, разметкой и доступными подходами."),
    Example("school-route", "transport", "gubinsky", "Пешеходный маршрут в Губинском округе", "62.0508", "129.7589",
            "Безопасный маршрут к школе", "На нескольких участках к школе неудобно идти пешком.",
            "Связать тротуары, улучшить переходы и осветить маршрут."),
    Example("garden", "yards", "oktyabrsky", "Дворовая зона в Октябрьском округе", "62.0412", "129.7324",
            "Сад отдыха между кварталами", "Открытая территория неудобна для прогулок и короткого отдыха.",
            "Создать сад с дорожками, скамейками и устойчивыми к морозу посадками."),
    Example("family-park", "play", "markha", "Общественная территория в Мархе", "62.1005", "129.7541",
            "Семейный парк в Мархе", "Игровые возможности района разбросаны по отдельным дворам.",
            "Объединить игровые, спортивные и тихие зоны на доступной территории."),
    Example("light-network", "light", "avtodorozhny", "Пешеходная сеть в Автодорожном округе", "62.0106", "129.6863",
            "Освещение районных пешеходных маршрутов", "Между остановками и дворами остаются тёмные участки.",
            "Составить единый маршрут освещения и обустроить тёмные участки."),
    Example("accessible-route", "spaces", "promyshlenny", "Маршрут в Промышленном округе", "62.0672", "129.7517",
            "Доступный маршрут между кварталами", "На маршруте встречаются перепады высоты и узкие проходы.",
            "Сделать непрерывный путь со съездами, ровным покрытием и местами отдыха."),
    Example("market-yard", "yards", "tsentralny", "Открытая площадка в центральной части города", "62.0311", "129.7461",
            "Двор для районных ярмарок", "Для небольших городских событий не хватает оборудованной площадки.",
            "Обустроить открытый двор с местами для торговли, навигацией и свободным проходом."),
)

CONTEST_NAME = "Демонстрационный конкурс «Городские пространства»"
ARCHIVE = (
    ("Демо: Маршруты для прогулок", "park-loop", "accessible-route", 24, 186, 124, ContestWinner.Status.IN_PROGRESS),
    ("Демо: Безопасный район", "school-route", "light-network", 51, 142, 97, ContestWinner.Status.COMPLETE),
    ("Демо: Пространства для семьи", "family-park", "sports-yard", 83, 159, 133, ContestWinner.Status.WAITING),
    ("Демо: Городские встречи", "winter-square", "market-yard", 112, 117, 85, ContestWinner.Status.PAUSED),
)


def _seed_winners(organizer, candidates):
    by_slug = {idea.demo_slug.removeprefix("direction-"): idea for idea in candidates}
    names = {record[0] for record in ARCHIVE}
    existing = set(ContestCycle.objects.filter(
        ballot__organizer=organizer, ballot__question__in=names,
    ).values_list("ballot__question", flat=True))
    for name, winner_slug, runner_slug, age, votes, runner_votes, status in ARCHIVE:
        if name in existing or winner_slug not in by_slug or runner_slug not in by_slug:
            continue
        ends_at = timezone.now() - timedelta(days=age)
        ballot = Ballot.objects.create(
            kind=Ballot.Kind.CONTEST, organizer=organizer, organizer_name=organizer.public_name, question=name,
        )
        first = VotingRound.objects.create(
            ballot=ballot, starts_at=ends_at - timedelta(days=14), ends_at=ends_at - timedelta(days=7),
            purpose="Архивный пример с вымышленными результатами.",
        )
        final = VotingRound.objects.create(
            ballot=ballot, starts_at=first.ends_at, ends_at=ends_at, purpose=first.purpose,
        )
        cycle = ContestCycle.objects.create(
            ballot=ballot, qualifying_round=first, final_round=final, finished_at=ends_at,
            finalist_limit=2, tie_break=ContestCycle.TieBreak.EARLIER,
        )
        entries = [
            cycle.entries.create(initiative=idea, admitted=True, **contests.entry_snapshot(idea))
            for idea in (by_slug[winner_slug], by_slug[runner_slug])
        ]
        # Подготовленные агрегаты демоистории. Записей от имени аккаунтов не создаём.
        for round_, scores in ((first, (votes + 16, runner_votes + 11)), (final, (votes, runner_votes))):
            options = VotingOption.objects.bulk_create([
                VotingOption(round=round_, candidate=entry, choice=VotingOption.Choice.PROJECT) for entry in entries
            ])
            round_.published_counts = {str(option.pk): score for option, score in zip(options, scores, strict=True)}
            round_.state = VotingRound.State.RESULTS_PUBLISHED
            round_.save(update_fields=["published_counts", "state"])
        ContestWinner.objects.create(cycle=cycle, entry=entries[0], votes=votes, status=status)


def seed_directions(*, residents, moderator, organizer):
    # Сериализует повторные запуски на одной базе, включая создание конкурса.
    User.objects.select_for_update().get(pk=organizer.pk)
    categories = Category.objects.in_bulk({example.category for example in LOCAL + CONTEST}, field_name="slug")
    territories = Territory.objects.in_bulk({example.district for example in LOCAL + CONTEST})
    candidates = []
    created_count = 0
    for kind, examples in ((Initiative.Kind.LOCAL, LOCAL), (Initiative.Kind.CONTEST, CONTEST)):
        for index, example in enumerate(examples):
            idea, created = Initiative.objects.get_or_create(demo_slug=f"direction-{example.slug}", defaults={
                "author": residents[index % len(residents)], "category": categories.get(example.category),
                "territory": territories.get(example.district), "address": example.place,
                "latitude": Decimal(example.latitude), "longitude": Decimal(example.longitude),
                "title": example.title, "description": example.problem, "solution": example.solution,
                "status": Initiative.Status.PUBLISHED, "kind": kind,
            })
            created_count += created
            if idea.status == Initiative.Status.PUBLISHED and idea.kind == Initiative.Kind.LOCAL:
                ensure_support_round(idea, moderator)
            if idea.status == Initiative.Status.PUBLISHED and idea.kind == Initiative.Kind.CONTEST:
                candidates.append(idea)

    already_seeded = ContestCycle.objects.filter(ballot__organizer=organizer, ballot__question=CONTEST_NAME).exists()
    if candidates and not already_seeded:
        now = timezone.now()
        cycle = contests.create_cycle(
            organizer=organizer, name=CONTEST_NAME, purpose="Вымышленные проекты для показа отбора и финала.",
            finalist_limit=5, tie_break=ContestCycle.TieBreak.EARLIER,
            starts_at=now + timedelta(minutes=5), cutoff=now + timedelta(days=7),
            final_starts_at=now + timedelta(days=7), ends_at=now + timedelta(days=14),
        )
        for idea in candidates:
            entry = contests.apply(cycle_id=cycle.pk, initiative_id=idea.pk, author=idea.author)
            contests.admit(cycle_id=cycle.pk, entry_id=entry.pk, organizer=organizer, approved=True)
    _seed_winners(organizer, candidates)
    return created_count
