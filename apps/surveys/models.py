from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Survey(models.Model):
    """Одновопросная анкета о частоте использования объекта."""
    question = _("Как часто вы пользуетесь этим местом?")
    initiative = models.ForeignKey("catalog.Initiative", on_delete=models.PROTECT)
    organizer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    organizer_name = models.CharField(_("Организатор"), max_length=120)
    purpose = models.CharField(_("Цель анкеты"), max_length=500)
    results_use = models.CharField(_("Как будут использованы ответы"), max_length=500)
    starts_at = models.DateTimeField(_("Начало по Якутску"))
    ends_at = models.DateTimeField(_("Окончание по Якутску"))

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(ends_at__gt=models.F("starts_at")), name="surveys_valid_period",
        )]


class SurveyResponse(models.Model):
    class Answer(models.TextChoices):
        DAILY = "daily", _("Каждый день")
        WEEKLY = "weekly", _("Несколько раз в неделю")
        RARELY = "rarely", _("Реже раза в неделю")
        NEVER = "never", _("Не пользуюсь")

    survey = models.ForeignKey(Survey, on_delete=models.PROTECT, related_name="responses")
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    answer = models.CharField(max_length=8, choices=Answer.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("survey", "account"), name="surveys_once")]
