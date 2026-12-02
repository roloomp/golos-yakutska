import json
import logging
from datetime import UTC, datetime

from django.db import transaction

audit_logger = logging.getLogger("golos.audit")
security_logger = logging.getLogger("golos.security")


def log_event(
    action, *, user_id=None, object_type=None, object_id=None, previous_status=None,
    status=None, route=None, status_code=None, scope=None, level=logging.INFO,
):
    fields = {
        "action": action,
        "user_id": user_id,
        "object_type": object_type,
        "object_id": object_id,
        "previous_status": previous_status,
        "status": status,
        "route": route,
        "status_code": status_code,
        "scope": scope,
    }
    logger = security_logger if level >= logging.WARNING else audit_logger
    logger.log(level, action, extra={"event_fields": fields})


def log_committed(action, **fields):
    transaction.on_commit(lambda: log_event(action, **fields), robust=True)


class FrameworkEventFilter(logging.Filter):
    def filter(self, record):
        # Rate-limit notices already come from RequestLimits. Routine 4xx responses need no second event.
        return (
            record.name != "django.request"
            or record.levelno >= logging.ERROR
            or getattr(record, "status_code", None) == 403
        )


def _framework_fields(record):
    # Django's message, arguments and traceback can contain URLs, credentials or SQL parameters.
    request = getattr(record, "request", None)
    match = getattr(request, "resolver_match", None)
    code = getattr(record, "status_code", None)
    if record.name == "django.security.csrf":
        action = "csrf_rejected"
    elif record.name == "django.request" and code == 403:
        action = "permission_denied"
    elif record.name == "django.server":
        action = "http_request"
    else:
        action = "framework_event"
    kwargs = match.kwargs if match else {}
    object_id = next(
        (kwargs[key] for key in ("comment_id", "initiative_id", "pk") if type(kwargs.get(key)) is int),
        None,
    )
    return {
        "action": action,
        "route": match.view_name if match else None,
        "status_code": code,
        "user_id": getattr(getattr(request, "_cached_user", None), "pk", None),
        "object_id": object_id,
        "error_type": record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else None,
    }


class EventFormatter(logging.Formatter):
    def format(self, record):
        fields = getattr(record, "event_fields", None)
        if fields is None:
            fields = _framework_fields(record)
        return json.dumps({
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            **{name: value for name, value in fields.items() if value is not None},
        }, ensure_ascii=False)
