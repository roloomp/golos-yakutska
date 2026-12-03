import logging
import sys

from django.db import InterfaceError, OperationalError
from django.http import JsonResponse
from django.shortcuts import render
from django.utils.cache import patch_vary_headers
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from .audit import log_event

ERRORS = {
    400: ("BAD_REQUEST", _("Не удалось обработать запрос"), _("Проверьте данные и повторите действие.")),
    403: ("FORBIDDEN", _("Действие недоступно"), _("Проверьте, под каким аккаунтом вы вошли.")),
    404: ("NOT_FOUND", _("Страница не найдена"), _("Проверьте адрес или вернитесь к списку инициатив.")),
    405: (
        "METHOD_NOT_ALLOWED",
        _("Этот способ запроса не поддерживается"),
        _("Повторите действие со страницы приложения."),
    ),
    409: ("CONFLICT", _("Действие недоступно"), _("Обновите страницу и проверьте текущее состояние.")),
    413: ("REQUEST_TOO_LARGE", _("Слишком большой запрос"), _("Уменьшите размер данных и отправьте их ещё раз.")),
    429: ("RATE_LIMITED", _("Слишком много запросов"), _("Слишком много запросов. Повторите через минуту.")),
    500: ("SERVER_ERROR", _("Произошла ошибка"), _("Попробуйте ещё раз позже.")),
    503: ("SERVICE_UNAVAILABLE", _("Сервис временно недоступен"), _("Повторите действие через несколько секунд.")),
}
DATABASE_ERRORS = (OperationalError, InterfaceError)


def error_response(request, status, *, code=None, message=None):
    default_code, heading, default_message = ERRORS[status]
    message = message or default_message
    if request.get_preferred_type(("text/html", "application/json")) == "application/json":
        response = JsonResponse({"code": code or default_code, "message": message}, status=status)
    else:
        # A session or an application context processor may itself need the unavailable database.
        response = render(None, "error.html", {"heading": heading, "message": message}, status=status)
    patch_vary_headers(response, ("Accept",))
    response["Cache-Control"] = "no-store"
    return response


def bad_request(request, exception):
    return error_response(request, 400)


def permission_denied(request, exception):
    return error_response(request, 403)


def not_found(request, exception):
    return error_response(request, 404)


def csrf_failure(request, reason=""):
    return error_response(
        request, 403, code="CSRF_FAILED", message=gettext("Обновите страницу и отправьте форму ещё раз."),
    )


def _database_unavailable(request):
    match = getattr(request, "resolver_match", None)
    log_event(
        "database_unavailable", route=match.view_name if match else None, status_code=503, level=logging.WARNING,
    )
    response = error_response(request, 503)
    response["Retry-After"] = "5"
    return response


def server_error(request):
    # Django calls handler500 while it is handling the original exception.
    if isinstance(sys.exception(), DATABASE_ERRORS):
        return _database_unavailable(request)
    return error_response(request, 500)


class ErrorResponses:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code == 405:
            allow = response.get("Allow")
            response = error_response(request, 405)
            if allow is not None:
                response["Allow"] = allow
        return response

    def process_exception(self, request, exception):
        if isinstance(exception, DATABASE_ERRORS):
            return _database_unavailable(request)
