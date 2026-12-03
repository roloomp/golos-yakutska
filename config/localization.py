from django.conf import settings
from django.utils import translation


def content_language():
    return translation.pgettext("Основной язык страницы (код языка для HTML)", "ru")


class InterfaceLocale:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        prefix = request.path_info.removeprefix("/").partition("/")[0]
        language = "sah" if prefix == "sah" else settings.LANGUAGE_CODE
        if prefix == settings.LANGUAGE_CODE:
            # Keep the older Russian URLs canonical while accepting an explicit /ru prefix.
            request.path_info = request.path_info.removeprefix(f"/{prefix}") or "/"
        request.LANGUAGE_CODE = language
        # Django's default path detection requires a compiled catalog for the chosen language.
        with translation.override(language):
            response = self.get_response(request)
            response.headers.setdefault("Content-Language", content_language())
        return response
