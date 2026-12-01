from django.conf import settings
from django.db import models


class Survey(models.Model):
    """Одновопросная анкета о частоте использования объекта."""
    question = "Как часто вы пользуетесь этим местом?"
    initiative = models.ForeignKey("catalog.Initiative", on_delete=models.PROTECT)
    organizer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    organizer_name = models.CharField("Организатор", max_length=120)
    purpose = models.CharField("Цель анкеты", max_length=500)
    results_use = models.CharField("Как будут использованы ответы", max_length=500)
    starts_at = models.DateTimeField("Начало по Якутску")
    ends_at = models.DateTimeField("Окончание по Якутску")

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(ends_at__gt=models.F("starts_at")), name="surveys_valid_period",
        )]


class SurveyResponse(models.Model):
    class Answer(models.TextChoices):
        DAILY = "daily", "Каждый день"
        WEEKLY = "weekly", "Несколько раз в неделю"
        RARELY = "rarely", "Реже раза в неделю"
        NEVER = "never", "Не пользуюсь"

    survey = models.ForeignKey(Survey, on_delete=models.PROTECT, related_name="responses")
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    answer = models.CharField(max_length=8, choices=Answer.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=("survey", "account"), name="surveys_once")]
