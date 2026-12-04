from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _


class Territory(models.Model):
    key = models.SlugField(primary_key=True, max_length=48)
    name = models.CharField(_("название"), max_length=120)

    class Meta:
        ordering = ("name", "key")
        verbose_name = _("территория")
        verbose_name_plural = _("территории")

    def __str__(self):
        return gettext(self.name)


class Category(models.Model):
    name = models.CharField(_("Название"), max_length=120, unique=True)
    slug = models.SlugField(_("Код для ссылки"), max_length=48, unique=True, allow_unicode=True)

    class Meta:
        ordering = ("name", "slug")
        verbose_name = _("категория инициатив")
        verbose_name_plural = _("категории инициатив")

    def __str__(self):
        return gettext(self.name)


class Initiative(models.Model):
    text_report = models.JSONField(default=dict, editable=False)

    class Kind(models.TextChoices):
        CONTEST = "contest", _("Конкурсная")
        LOCAL = "local", _("Локальная")

    class Status(models.TextChoices):
        DRAFT = "DRAFT", _("Черновик")
        IN_MODERATION = "IN_MODERATION", _("На модерации")
        NEEDS_REVISION = "NEEDS_REVISION", _("Нужна доработка")
        PUBLISHED = "PUBLISHED", _("Опубликовано")

    address = models.CharField(_("Адрес объекта"), max_length=240, blank=True)
    solution = models.TextField(_("Предлагаемое решение"), blank=True)
    demo_slug = models.SlugField(unique=True, null=True, editable=False)  # noqa: DJ001
    citywide = models.BooleanField(_("Общегородская инициатива"), default=False)
    kind = models.CharField(_("Тип инициативы"), max_length=7, choices=Kind.choices, blank=True)
    merged_into = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="merged_reports",
    )
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, verbose_name=_("категория"),
    )
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    title = models.CharField("заголовок", max_length=200)
    description = models.TextField("описание")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    territory = models.ForeignKey(
        Territory, on_delete=models.PROTECT, null=True, blank=True, verbose_name=_("территория")
    )
    latitude = models.DecimalField(
        "широта", max_digits=8, decimal_places=6, null=True, blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        "долгота", max_digits=9, decimal_places=6, null=True, blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        indexes = [models.Index(fields=("status", "-id"), name="catalog_status_recent_idx")]
        permissions = [("view_statistics", "Просмотр общей статистики")]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(latitude__isnull=True, longitude__isnull=True)
                | models.Q(latitude__isnull=False, longitude__isnull=False,
                           latitude__range=(-90, 90), longitude__range=(-180, 180)),
                name="catalog_initiative_valid_point",
            ),
        ]

    def __str__(self):
        return self.title


class InitiativeCorrection(models.Model):
    text_report = models.JSONField(default=dict, editable=False)

    class Status(models.TextChoices):
        PENDING = "PENDING", _("На проверке")
        APPROVED = "APPROVED", _("Опубликовано")
        REJECTED = "REJECTED", _("Отклонено")

    initiative = models.ForeignKey(Initiative, on_delete=models.PROTECT, related_name="corrections")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    before = models.JSONField()
    proposed = models.JSONField()
    reason = models.CharField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")
    review_reason = models.CharField(max_length=1000, blank=True)
    reviewed_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ("-pk",)
        constraints = [
            models.UniqueConstraint(fields=("initiative",), condition=models.Q(status="PENDING"),
                                    name="catalog_one_pending_correction"),
        ]


class Favorite(models.Model):
    account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    initiative = models.ForeignKey(Initiative, on_delete=models.CASCADE, related_name="favorites")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("account", "initiative"), name="catalog_favorite_account_initiative_uniq"),
        ]


class StatusEvent(models.Model):
    initiative = models.ForeignKey(Initiative, on_delete=models.PROTECT, related_name="status_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    previous_status = models.CharField(max_length=16, choices=Initiative.Status.choices)
    next_status = models.CharField(max_length=16, choices=Initiative.Status.choices)
    reason = models.CharField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-id",)
        indexes = [
            models.Index(
                fields=("initiative", "next_status", "-created_at", "-id"), name="catalog_submission_event_idx",
            ),
        ]


class Photo(models.Model):
    initiative = models.ForeignKey(Initiative, on_delete=models.CASCADE, related_name="photos")
    # Only the resized, metadata-free JPEG is retained in the private database.
    image = models.BinaryField()
    approved = models.BooleanField(default=False)


class Comment(models.Model):
    text_report = models.JSONField(default=dict, editable=False)

    class State(models.TextChoices):
        PENDING = "pending", _("На модерации")
        APPROVED = "approved", _("Опубликован")
        REJECTED = "rejected", _("Отклонён")

    initiative = models.ForeignKey(Initiative, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    text = models.CharField(max_length=1500)
    state = models.CharField(max_length=10, choices=State.choices, default=State.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(null=True, editable=False)
    published_at = models.DateTimeField(null=True, editable=False)
    submission_id = models.UUIDField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("initiative", "author", "submission_id"), name="catalog_comment_unique_submission",
            ),
        ]


class CommentReport(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Новая")
        PROCESSED = "processed", _("Обработана")
        REJECTED = "rejected", _("Отклонена")

    comment = models.ForeignKey(Comment, on_delete=models.SET_NULL, null=True, related_name="reports")
    initiative = models.ForeignKey(Initiative, on_delete=models.CASCADE)
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="comment_reports")
    reason = models.CharField(max_length=1000)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, editable=False)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="reviewed_comment_reports",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("comment", "reporter"), name="catalog_unique_comment_report"),
            models.CheckConstraint(
                condition=models.Q(status="pending", reviewer__isnull=True, reviewed_at__isnull=True)
                | models.Q(status__in=("processed", "rejected"), reviewer__isnull=False, reviewed_at__isnull=False),
                name="catalog_comment_report_review_metadata",
            ),
        ]
