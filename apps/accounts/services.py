"""Правила допуска к голосованию. Проверяются на сервере, не в интерфейсе."""

from django.utils import timezone

# Код отказа из контракта голосования (docs/architecture/data-model.md), если нет допуска.
NOT_ELIGIBLE = "NOT_ELIGIBLE"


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
