from django.conf.urls.i18n import i18n_patterns
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView, TemplateView

from . import errors

handler400 = errors.bad_request
handler403 = errors.permission_denied
handler404 = errors.not_found
handler500 = errors.server_error

urlpatterns = [path("admin/", admin.site.urls)]
urlpatterns += i18n_patterns(
    path("", RedirectView.as_view(pattern_name="catalog:index", query_string=True), name="home"),
    path("guide/", TemplateView.as_view(template_name="guide.html"), name="guide"),
    path("about/", TemplateView.as_view(template_name="about.html"), name="about"),
    path("accounts/", include("apps.accounts.urls")),
    path("initiatives/", include("apps.catalog.urls")),
    path("surveys/", include("apps.surveys.urls")),
    path("polls/", include("apps.polls.urls")),
    prefix_default_language=False,
)
