from django.conf import settings
from django.utils.functional import SimpleLazyObject

from .notifications import inbox


def registration(request):
    return {
        "registration_open": not settings.PUBLIC_DEMO,
        "password_management_open": not settings.PUBLIC_DEMO,
        "catalog_writable": settings.CATALOG_WRITE_ENABLED,
        "polls_writable": settings.POLLS_WRITE_ENABLED,
        "unread_notifications": SimpleLazyObject(
            lambda: inbox(request.user).filter(read_at__isnull=True).count() if request.user.is_authenticated else 0
        ),
    }
