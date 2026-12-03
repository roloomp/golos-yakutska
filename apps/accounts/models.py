from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.db.models.functions import Upper
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from .phone import normalize_phone, validate_phone


class Role(models.TextChoices):
    RESIDENT = "RESIDENT", _("Житель")
    MODERATOR = "MODERATOR", _("Модератор")
    ORGANIZER = "ORGANIZER", _("Организатор")


class UserManager(BaseUserManager):
    def _create_user(self, phone, password, **extra_fields):
        user = self.model(phone=normalize_phone(phone), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(phone, password, **extra_fields)

    def create_superuser(self, phone, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields["is_staff"] is not True:
            raise ValueError("У суперпользователя должно быть is_staff=True.")
        if extra_fields["is_superuser"] is not True:
            raise ValueError("У суперпользователя должно быть is_superuser=True.")
        return self._create_user(phone, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """Аккаунт жителя. Вход по номеру телефона и паролю.

    Подключение «Госуслуг» это демонстрационная заглушка: она только ставит
    отметку gosuslugi_linked_at и ничего не проверяет. Голосовать можно
    только с этой отметкой (apps.accounts.services.is_eligible_to_vote).
    """

    phone = models.CharField(
        _("номер телефона"),
        max_length=12,
        unique=True,
        validators=[validate_phone],
        error_messages={"unique": _("Этот номер уже зарегистрирован.")},
    )
    territory = models.ForeignKey(
        "catalog.Territory", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name=_("Мой округ"),
    )
    display_name = models.CharField(_("имя для комментариев"), max_length=60, blank=True)
    email = models.EmailField(_("почта для восстановления"), blank=True)
    recovery_code_hash = models.CharField(max_length=64, blank=True, editable=False)
    role = models.CharField("роль", max_length=16, choices=Role.choices, default=Role.RESIDENT)
    gosuslugi_linked_at = models.DateTimeField(
        "«Госуслуги» подключены (заглушка)", null=True, blank=True
    )
    is_active = models.BooleanField("активен", default=True)
    is_staff = models.BooleanField("доступ в админку", default=False)
    date_joined = models.DateTimeField("дата регистрации", default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "phone"
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = "пользователь"
        verbose_name_plural = "пользователи"
        constraints = [
            models.UniqueConstraint(Upper("email"), condition=~models.Q(email=""), name="accounts_user_email_unique"),
        ]

    def __str__(self):
        return self.public_name

    def get_short_name(self):
        return self.public_name

    @property
    def public_name(self):
        """Имя, которое можно показывать другим людям. Телефон сюда не попадает."""
        return self.display_name or gettext("Житель №%(id)s") % {"id": self.pk}

    @property
    def has_gosuslugi(self):
        return self.gosuslugi_linked_at is not None


class PasswordResetRequest(models.Model):
    email = models.EmailField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


class Notification(models.Model):
    class Kind(models.TextChoices):
        INITIATIVE_STATUS = "initiative_status", _("Статус инициативы изменился")
        ROUND_STARTED = "round_started", _("Голосование началось")
        ROUND_ENDED = "round_ended", _("Голосование завершилось")

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    kind = models.CharField(max_length=17, choices=Kind.choices)
    status_event = models.ForeignKey("catalog.StatusEvent", null=True, on_delete=models.CASCADE)
    round = models.ForeignKey("polls.VotingRound", null=True, on_delete=models.CASCADE)
    available_at = models.DateTimeField()
    read_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=("recipient", "-available_at", "-id"), name="accounts_notification_inbox")]
        constraints = [
            models.UniqueConstraint(fields=("recipient", "status_event"), name="accounts_notification_status_event"),
            models.UniqueConstraint(fields=("recipient", "round", "kind"), name="accounts_notification_round_event"),
            models.CheckConstraint(
                condition=models.Q(kind="initiative_status", status_event__isnull=False, round__isnull=True)
                | models.Q(kind__in=("round_started", "round_ended"), status_event__isnull=True, round__isnull=False),
                name="accounts_notification_event_source",
            ),
        ]
