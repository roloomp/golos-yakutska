"""Ограничения контролируемого стенда. IP берётся только у сетевого соединения."""
import logging
import time
import unicodedata

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.urls import Resolver404, resolve
from django.utils.crypto import salted_hmac

from apps.accounts.phone import normalize_phone
from apps.catalog.photos import MAX_PHOTO_BYTES, MAX_PHOTOS

from .audit import log_event
from .errors import error_response

WINDOW = 60
# Предел запросов на сетевой адрес и на аккаунт за минуту.
RULES = {
    "accounts:register": (12, 0),
    "accounts:login": (40, 10),
    "accounts:password_change": (12, 5),
    "accounts:recovery_code": (12, 5),
    "accounts:password_recover": (12, 5),
    "accounts:password_reset": (12, 5),
    "accounts:password_reset_confirm": (12, 0),
    "accounts:data_export": (12, 5),
    "admin:login": (40, 10),
    "surveys:detail": (120, 12),
    "polls:vote": (120, 12),
    "polls:status": (240, 60),
    "polls:results": (240, 60),
    "catalog:index": (180, 0),
    "polls:index": (180, 0),
    "catalog:edit_comment": (60, 8),
    "accounts:profile": (60, 12),
    "catalog:comment": (60, 8),
    "catalog:create": (60, 12),
    "catalog:edit": (60, 12),
    "catalog:submit": (30, 6),
    "catalog:submission_preview": (60, 12),
    "catalog:corrections": (60, 6),
    "catalog:suggestion": (24, 4),
    "catalog:geocode": (60, 10),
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
        log_event("request_limit", route=route, scope=scope, status_code=429, level=logging.WARNING)
    return count > limit


class RequestLimits:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        length = request.META.get("CONTENT_LENGTH")
        if length:
            if not length.isascii() or not length.isdecimal():
                return error_response(request, 400)
            if len(length) > 10 or int(length) > self.body_limit(request, int(length)):
                return error_response(request, 413)
        return self.get_response(request)

    @staticmethod
    def body_limit(request, length):
        limit = settings.DATA_UPLOAD_MAX_MEMORY_SIZE
        if (limit < length <= limit + MAX_PHOTOS * MAX_PHOTO_BYTES
                and request.method == "POST" and request.content_type == "multipart/form-data"):
            try:
                match = resolve(request.path_info)
            except Resolver404:
                pass
            else:
                if match.view_name in {"catalog:create", "catalog:edit"}:
                    return limit + MAX_PHOTOS * MAX_PHOTO_BYTES
        return limit

    def process_view(self, request, view, args, kwargs):
        route = request.resolver_match.view_name
        read_only_routes = {
            "polls:status", "polls:results", "catalog:index", "polls:index", "catalog:submission_preview",
        }
        if route not in RULES or (request.method != "POST" and route not in read_only_routes):
            return None
        response = self.check_route(request, route)
        if response is not None:
            return response
        if route in {"catalog:create", "catalog:edit"} and request.POST.get("action") == "submit":
            return self.check_route(request, "catalog:submit")
        return None

    @staticmethod
    def check_route(request, route):
        peer_limit, user_limit = RULES[route]
        blocked = exhausted(route, "peer", request.META.get("REMOTE_ADDR", ""), peer_limit)
        if not blocked and user_limit:
            account_route = "accounts:login" if route == "admin:login" else route
            if account_route == "accounts:login" or route == "accounts:password_recover":
                field = "phone" if route == "accounts:password_recover" else "username"
                raw = request.POST.get(field, "").strip()
                try:
                    identity = normalize_phone(raw) if len(raw) <= 32 else None
                except ValidationError:
                    identity = None
            elif route == "accounts:password_reset":
                email = request.POST.get("email", "").strip()
                identity = unicodedata.normalize("NFKC", email).casefold() if len(email) <= 254 else None
            else:
                identity = request.user.pk
            if identity:
                blocked = exhausted(account_route, "account", identity, user_limit)
        if blocked:
            response = error_response(request, 429)
            response["Retry-After"] = str(WINDOW)
            return response
        return None
