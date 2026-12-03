from base64 import b64encode
from secrets import compare_digest

from django.conf import settings
from django.http import HttpResponse
from django.utils.cache import add_never_cache_headers
from django.utils.deprecation import MiddlewareMixin
from django.utils.translation import gettext

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://unpkg.com/leaflet@1.9.4/dist/leaflet.js; "
    "style-src 'self' 'unsafe-inline' https://unpkg.com/leaflet@1.9.4/dist/leaflet.css; "
    "img-src 'self' data: blob: https://tiles.api-maps.yandex.ru/v1/tiles/ "
    "https://unpkg.com/leaflet@1.9.4/dist/images/; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


class BrowserSecurity:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response


class TunnelAccess(MiddlewareMixin):
    def __init__(self, get_response):
        super().__init__(get_response)
        password = settings.TUNNEL_ACCESS_PASSWORD
        self.authorization = b64encode(f"demo:{password}".encode()) if password else b""

    def process_request(self, request):
        if not self.authorization:
            return None

        request.get_host()
        scheme, _, credentials = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "basic" and compare_digest(credentials.encode(), self.authorization):
            return None

        return HttpResponse(
            gettext("Для доступа к тестовому стенду нужен пароль."),
            status=401,
            headers={"WWW-Authenticate": 'Basic realm="Golos demo", charset="UTF-8"'},
        )

    def process_response(self, request, response):
        if self.authorization:
            add_never_cache_headers(response)
        return response
