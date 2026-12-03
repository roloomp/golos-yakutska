from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Ballot(models.Model):
    initiative = models.ForeignKey("catalog.Initiative", on_delete=models.PROTECT)
    organizer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    organizer_name = models.CharField(max_length=120)
    question = models.CharField(max_length=250)


class VotingRound(models.Model):
    class State(models.TextChoices):
        DRAFT = "DRAFT", _("Черновик")
        SCHEDULED = "SCHEDULED", _("Запланировано")
        OPEN = "OPEN", _("Открыто")
        CLOSED = "CLOSED", _("Голосование завершено")
        RESULTS_PUBLISHED = "RESULTS_PUBLISHED", _("Итоги опубликованы")

    ballot = models.ForeignKey(Ballot, on_delete=models.PROTECT, related_name="rounds")
    review = models.ForeignKey("decisions.Review", on_delete=models.PROTECT)
    state = models.CharField(max_length=17, choices=State.choices, default=State.DRAFT)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    purpose = models.TextField()
    results_use = models.TextField()
    rules_version = models.PositiveSmallIntegerField(default=1)
    published_counts = models.JSONField(null=True, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(starts_at__lt=models.F("ends_at")),
                name="polls_round_valid_period",
            ),
        ]

    def effective_state(self, now):
        if self.state in (self.State.SCHEDULED, self.State.OPEN):
            if now >= self.ends_at:
                return self.State.CLOSED
            if now >= self.starts_at:
                return self.State.OPEN
        return self.state

    def is_open(self, now):
        return (
            self.effective_state(now) == self.State.OPEN
            and self.starts_at <= now < self.ends_at
        )


class VotingOption(models.Model):
    class Choice(models.TextChoices):
        SUPPORT = "SUPPORT", _("Поддерживаю")
        OPPOSE = "OPPOSE", _("Не поддерживаю")
        ABSTAIN = "ABSTAIN", _("Воздержался")

    round = models.ForeignKey(VotingRound, on_delete=models.PROTECT, related_name="options")
    choice = models.CharField(max_length=7, choices=Choice.choices)

    class Meta:
        ordering = ("pk",)
        constraints = [
            models.UniqueConstraint(fields=("id", "round"), name="polls_option_id_round_uniq"),
            models.UniqueConstraint(fields=("round", "choice"), name="polls_option_choice_uniq"),
        ]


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
