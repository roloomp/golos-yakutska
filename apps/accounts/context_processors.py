from django.conf import settings


def registration(request):
    return {
        "registration_open": not settings.PUBLIC_DEMO,
        "catalog_writable": settings.CATALOG_WRITE_ENABLED,
        "polls_writable": settings.POLLS_WRITE_ENABLED,
    }
