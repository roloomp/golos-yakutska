from django import template
from django.urls import get_script_prefix

from config.localization import content_language

register = template.Library()
register.simple_tag(content_language)


@register.simple_tag(takes_context=True)
def language_url(context, language):
    request = context["request"]
    path = request.get_full_path_info()
    if path.startswith("/sah/"):
        path = path.removeprefix("/sah")
    return f"{get_script_prefix().rstrip('/')}/{language}{path}"
