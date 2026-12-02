"""Ограничения контролируемого стенда. IP берётся только у сетевого соединения."""
import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.http import HttpResponse, JsonResponse
from django.utils.crypto import salted_hmac

from apps.accounts.phone import normalize_phone

logger = logging.getLogger("golos.security")
WINDOW = 60
# Предел запросов на сетевой адрес и на аккаунт за минуту.
RULES = {
    "accounts:register": (12, 0),
    "accounts:login": (40, 10),
    "accounts:password_change": (12, 5),
    "accounts:recovery_code": (12, 5),
    "accounts:password_recover": (12, 0),
    "admin:login": (40, 10),
    "surveys:detail": (120, 12),
    "polls:vote": (120, 12),
    "polls:status": (240, 60),
    "catalog:index": (180, 0),
    "polls:index": (180, 0),
    "catalog:comment": (60, 8),
    "catalog:create": (60, 12),
    "catalog:suggestion": (24, 4),
}


def exhausted(route, scope, identity, limit):
    now = int(time.time())
    digest = salted_hmac("request-limit", str(identity)).hexdigest()
    key = f"limit:{route}:{scope}:{now // WINDOW}:{digest}"
    if cache.add(key, 1, WINDOW + 1):
        return False
    try:
        count = cache.incr(key)
    except ValueError:  # Entry expired between add and increment.
        return False
    if count == limit + 1:
        logger.warning("request_limit route=%s scope=%s", route, scope)
    return count > limit


class RequestLimits:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        length = request.META.get("CONTENT_LENGTH")
        upload = (request.method == "POST" and request.path_info.startswith("/initiatives/")
                  and request.path_info.endswith(("/new/", "/edit/"))
                  and request.content_type == "multipart/form-data")
        limit = settings.DATA_UPLOAD_MAX_MEMORY_SIZE + (16 * 1024**2 if upload else 0)
        if length and (not length.isascii() or not length.isdecimal() or len(length) > 10
                       or int(length) > limit):
            return HttpResponse("Слишком большой запрос.", status=413)
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, OperationalError):
            logger.warning("database_unavailable route=%s", request.resolver_match.view_name)
            response = HttpResponse("Сервис временно занят. Обновите страницу через несколько секунд.", status=503)
            response["Retry-After"] = "5"
            response["Cache-Control"] = "no-store"
            return response

    def process_view(self, request, view, args, kwargs):
        route = request.resolver_match.view_name
        read_only_routes = {"polls:status", "catalog:index", "polls:index"}
        if route not in RULES or (request.method != "POST" and route not in read_only_routes):
            return None
        peer_limit, user_limit = RULES[route]
        blocked = exhausted(route, "peer", request.META.get("REMOTE_ADDR", ""), peer_limit)
        if not blocked and user_limit:
            if route in ("accounts:login", "admin:login"):
                try:
                    identity = normalize_phone(request.POST.get("username", "")[:32])
                except ValidationError:
                    identity = None
            else:
                identity = request.user.pk
            if identity:
                blocked = exhausted(route, "account", identity, user_limit)
        if blocked:
            message = "Слишком много запросов. Повторите через минуту."
            if request.headers.get("Accept") == "application/json":
                response = JsonResponse({"code": "RATE_LIMITED", "message": message}, status=429)
            else:
                response = HttpResponse(message, status=429)
            response["Retry-After"] = str(WINDOW)
            response["Cache-Control"] = "no-store"
            return response
        return None
