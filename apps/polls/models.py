from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Ballot(models.Model):
    class Kind(models.TextChoices):
        LEGACY = "legacy", _("Голосование по инициативе")
        LOCAL = "local", _("Поддержка локальной инициативы")
        CONTEST = "contest", _("Конкурс")

    kind = models.CharField(max_length=7, choices=Kind.choices, default=Kind.LEGACY)
    initiative = models.ForeignKey("catalog.Initiative", null=True, on_delete=models.PROTECT)
    organizer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    organizer_name = models.CharField(max_length=120)
    question = models.CharField(max_length=250)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["initiative"], condition=models.Q(kind="local"),
                                    name="polls_one_local_ballot"),
            models.CheckConstraint(
                condition=models.Q(kind="contest", initiative__isnull=True)
                | models.Q(kind__in=["legacy", "local"], initiative__isnull=False),
                name="polls_ballot_initiative_by_kind",
            ),
        ]


class VotingRound(models.Model):
    class State(models.TextChoices):
        DRAFT = "DRAFT", _("Черновик")
        SCHEDULED = "SCHEDULED", _("Запланировано")
        OPEN = "OPEN", _("Открыто")
        CLOSED = "CLOSED", _("Голосование завершено")
        RESULTS_PUBLISHED = "RESULTS_PUBLISHED", _("Итоги опубликованы")

    ballot = models.ForeignKey(Ballot, on_delete=models.PROTECT, related_name="rounds")
    review = models.ForeignKey("decisions.Review", on_delete=models.PROTECT, null=True)
    state = models.CharField(max_length=17, choices=State.choices, default=State.DRAFT)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True)
    purpose = models.TextField()
    results_use = models.TextField()
    rules_version = models.PositiveSmallIntegerField(default=1)
    published_counts = models.JSONField(null=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(ends_at__isnull=True) | models.Q(starts_at__lt=models.F("ends_at")),
                name="polls_round_valid_period",
            ),
        ]

    def effective_state(self, now):
        if self.state in (self.State.SCHEDULED, self.State.OPEN):
            if self.ends_at is not None and now >= self.ends_at:
                return self.State.CLOSED
            if now >= self.starts_at:
                return self.State.OPEN
        return self.state

    def is_open(self, now):
        return (
            self.effective_state(now) == self.State.OPEN
            and self.starts_at <= now
            and (self.ends_at is None or now < self.ends_at)
        )


class VotingOption(models.Model):
    class Choice(models.TextChoices):
        SUPPORT = "SUPPORT", _("Поддерживаю")
        OPPOSE = "OPPOSE", _("Не поддерживаю")
        ABSTAIN = "ABSTAIN", _("Воздержался")
        PROJECT = "PROJECT", _("Проект конкурса")

    round = models.ForeignKey(VotingRound, on_delete=models.PROTECT, related_name="options")
    choice = models.CharField(max_length=7, choices=Choice.choices)
    candidate = models.ForeignKey("ContestEntry", null=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(fields=("id", "round"), name="polls_option_id_round_uniq"),
            models.UniqueConstraint(fields=("round", "choice"), condition=models.Q(candidate__isnull=True),
                                    name="polls_option_choice_uniq"),
            models.UniqueConstraint(fields=("round", "candidate"), condition=models.Q(candidate__isnull=False),
                                    name="polls_option_candidate_uniq"),
            models.CheckConstraint(
                condition=models.Q(choice="PROJECT", candidate__isnull=False)
                | models.Q(choice__in=["SUPPORT", "OPPOSE", "ABSTAIN"], candidate__isnull=True),
                name="polls_option_candidate_by_choice",
            ),
        ]

    @property
    def label(self):
        return self.candidate.title if self.candidate_id else self.get_choice_display()


class Vote(models.Model):
    round = models.ForeignKey(VotingRound, on_delete=models.PROTECT, related_name="votes")
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    option = models.ForeignKey(VotingOption, on_delete=models.PROTECT, related_name="votes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("round", "account"), name="polls_vote_round_account_uniq"
            ),
        ]


class ContestCycle(models.Model):
    class TieBreak(models.TextChoices):
        EARLIER = "earlier", _("Выше заявка, поданная раньше")
        LATER = "later", _("Выше заявка, поданная позже")

    ballot = models.OneToOneField(Ballot, on_delete=models.PROTECT, related_name="contest")
    qualifying_round = models.OneToOneField(VotingRound, on_delete=models.PROTECT, related_name="+")
    final_round = models.OneToOneField(VotingRound, on_delete=models.PROTECT, related_name="+")
    finalist_limit = models.PositiveSmallIntegerField()
    tie_break = models.CharField(max_length=7, choices=TieBreak.choices)
    finished_at = models.DateTimeField(null=True)


class ContestEntry(models.Model):
    cycle = models.ForeignKey(ContestCycle, on_delete=models.PROTECT, related_name="entries")
    initiative = models.ForeignKey("catalog.Initiative", on_delete=models.PROTECT, related_name="contest_entries")
    title = models.CharField(max_length=200)
    description = models.TextField()
    address = models.CharField(max_length=240, blank=True)
    latitude = models.DecimalField(max_digits=8, decimal_places=6, null=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True)
    photo = models.ForeignKey("catalog.Photo", null=True, on_delete=models.PROTECT)
    admitted = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cycle", "initiative"], name="polls_one_entry_per_cycle"),
        ]


class ContestWinner(models.Model):
    class Status(models.TextChoices):
        WAITING = "waiting", _("Ожидает реализации")
        IN_PROGRESS = "progress", _("В работе")
        COMPLETE = "complete", _("Реализована")
        PAUSED = "paused", _("Приостановлена")

    cycle = models.OneToOneField(ContestCycle, on_delete=models.PROTECT, related_name="winner")
    entry = models.OneToOneField(ContestEntry, on_delete=models.PROTECT)
    votes = models.PositiveIntegerField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.WAITING)
