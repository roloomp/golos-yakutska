from django.conf import settings
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.views import PasswordResetCompleteView, PasswordResetConfirmView, PasswordResetDoneView
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.generic import FormView

from .models import PasswordResetRequest, User

RESET_EMAIL_TEMPLATE = "accounts/password_reset_email.txt"
RESET_SUBJECT_TEMPLATE = "accounts/password_reset_subject.txt"


def password_reset_available():
    return not settings.PUBLIC_DEMO and bool(settings.PASSWORD_RESET_ORIGIN)


class PasswordResetAccessMixin:
    @method_decorator(never_cache)
    @method_decorator(sensitive_post_parameters())
    def dispatch(self, request, *args, **kwargs):
        if not password_reset_available():
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class ResetRequestView(PasswordResetAccessMixin, FormView):
    template_name = "accounts/password_reset.html"
    form_class = PasswordResetForm
    success_url = reverse_lazy("accounts:password_reset_done")
    extra_context = {"heading": _("Восстановление пароля по почте")}

    def form_valid(self, form):
        PasswordResetRequest.objects.create(email=form.cleaned_data["email"])
        return super().form_valid(form)


class ResetDoneView(PasswordResetAccessMixin, PasswordResetDoneView):
    template_name = "accounts/password_reset.html"
    extra_context = {"heading": _("Запрос принят"), "reset_requested": True}


class ResetConfirmView(PasswordResetAccessMixin, PasswordResetConfirmView):
    template_name = "accounts/password_reset.html"
    success_url = reverse_lazy("accounts:password_reset_complete")
    extra_context = {"heading": _("Новый пароль"), "reset_confirm": True}

    def dispatch(self, request, *args, **kwargs):
        if request.method == "POST":
            # Validate the token against the locked row, including when a recovery code is used concurrently.
            with transaction.atomic():
                response = super().dispatch(request, *args, **kwargs)
        else:
            response = super().dispatch(request, *args, **kwargs)
        if kwargs["token"] != self.reset_url_token:
            response["Referrer-Policy"] = "no-referrer"
        return response

    def get_user(self, uidb64):
        user = super().get_user(uidb64)
        if user is not None and self.request.method == "POST":
            user = User.objects.select_for_update().filter(pk=user.pk).first()
        if user and user.is_active and user.email and user.has_usable_password():
            return user
        return None

    def form_valid(self, form):
        self.user.recovery_code_hash = ""
        return super().form_valid(form)


class ResetCompleteView(PasswordResetAccessMixin, PasswordResetCompleteView):
    template_name = "accounts/password_reset.html"
    extra_context = {"heading": _("Пароль изменён"), "reset_complete": True}
