"""Операции с аккаунтом и проверка допуска к голосованию."""

from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.debug import sensitive_variables

# Код отказа из контракта голосования (docs/architecture/data-model.md), если нет допуска.
NOT_ELIGIBLE = "NOT_ELIGIBLE"


@sensitive_variables("code")
def recovery_code_digest(user, code):
    # A reset code also becomes invalid after a password change through admin or the CLI.
    return salted_hmac(
        "accounts.password_recovery", f"{user.pk}:{user.password}:{code}", algorithm="sha256",
    ).hexdigest()


def link_gosuslugi_stub(user):
    """Подключает демонстрационную заглушку «Госуслуг». Повторный вызов ничего не меняет."""
    if user.gosuslugi_linked_at is None:
        user.gosuslugi_linked_at = timezone.now()
        user.save(update_fields=["gosuslugi_linked_at"])
    return user


def is_eligible_to_vote(user):
    """Можно ли аккаунту голосовать: вошёл, активен, заглушка «Госуслуг» подключена."""
    return bool(
        user is not None
        and user.is_authenticated
        and user.is_active
        and getattr(user, "gosuslugi_linked_at", None) is not None
    )
