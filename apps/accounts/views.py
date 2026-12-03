from secrets import token_urlsafe

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from config.audit import log_committed

from .forms import (
    CurrentPasswordForm,
    PhoneAuthenticationForm,
    ProfileForm,
    RecoveryCredentialsForm,
    RecoveryEmailForm,
    RegistrationForm,
)
from .models import User
from .notifications import inbox
from .public_profiles import public_activity, public_contributions
from .services import link_gosuslugi_stub, recovery_code_digest

EMAIL_CONSTRAINT = "accounts_user_email_unique"


def _violated_constraint(exc):
    return getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)


def _next_url(request):
    """Адрес возврата из параметра next. Чужие и небезопасные адреса отбрасываются."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return target
    return ""


class UserLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = PhoneAuthenticationForm


@sensitive_post_parameters()
@never_cache
@require_http_methods(["GET", "POST"])
def register(request):
    if settings.PUBLIC_DEMO:
        raise PermissionDenied
    if request.user.is_authenticated:
        return redirect(_next_url(request) or "accounts:profile")
    if request.method == "POST":
        form = RegistrationForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    user = form.save()
                    log_committed("account.registered", user_id=user.pk, object_type="account", object_id=user.pk)
            except IntegrityError as exc:
                if getattr(exc.__cause__, "sqlstate", None) != "23505":
                    raise
                if _violated_constraint(exc) == EMAIL_CONSTRAINT:
                    form.add_error("email", gettext("Эта почта уже привязана к другому аккаунту."))
                else:
                    form.add_error("phone", gettext("Этот номер уже зарегистрирован."))
            else:
                login(request, user)
                messages.success(request, gettext("Аккаунт создан."))
                return redirect(_next_url(request) or "accounts:profile")
    else:
        form = RegistrationForm()
    return render(request, "accounts/register.html", {
        "form": form, "next": _next_url(request), "test_data_only": bool(settings.TUNNEL_ACCESS_PASSWORD),
    })


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def profile(request):
    form = ProfileForm(
        request.POST if request.method == "POST" else None, instance=request.user,
        allow_name=not settings.PUBLIC_DEMO,
    )
    if request.method == "POST" and form.is_valid():
        changed = [field for field in form.changed_data if field == "territory" or field in request.POST]
        form.save(commit=False).save(update_fields=changed)
        messages.success(request, gettext("Профиль сохранён."))
        return redirect(_next_url(request) or "accounts:profile")
    initiatives, comments = public_contributions(request.user.pk)
    return render(request, "accounts/profile.html", {
        "next": _next_url(request), "form": form,
        "has_public_profile": initiatives.exists() or comments.exists(),
    })


@never_cache
@require_GET
def public_profile(request, pk):
    initiatives, comments = public_contributions(pk)
    if not (initiatives.exists() or comments.exists()):
        raise Http404
    author = get_object_or_404(User.objects.only("display_name"), pk=pk)
    initiatives_page = Paginator(
        initiatives.order_by(F("created_at").desc(nulls_last=True), "-pk").values("id", "title", "category__name"),
        10,
    ).get_page(request.GET.get("initiatives_page"))
    activity_page = Paginator(public_activity(initiatives, comments), 10).get_page(request.GET.get("activity_page"))
    return render(request, "accounts/public_profile.html", {
        "display_name": author.public_name, "initiatives_page": initiatives_page, "activity_page": activity_page,
    })


@sensitive_variables()
def _save_new_password(form):
    user = form.save(commit=False)
    user.recovery_code_hash = ""
    user.save(update_fields=["password", "recovery_code_hash"])
    return user


@login_required
@sensitive_post_parameters()
@sensitive_variables()
@never_cache
@require_http_methods(["GET", "POST"])
def password_change(request):
    if settings.PUBLIC_DEMO:
        raise PermissionDenied
    form = PasswordChangeForm(request.user)
    if request.method == "POST":
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk, is_active=True)
            form = PasswordChangeForm(user, request.POST)
            if form.is_valid():
                _save_new_password(form)
                update_session_auth_hash(request, user)
                messages.success(request, gettext("Пароль изменён."))
                return redirect("accounts:profile")
    return render(request, "accounts/password_form.html", {
        "form": form, "heading": gettext("Сменить пароль"), "submit_label": gettext("Сменить пароль"),
    })


@login_required
@sensitive_post_parameters()
@sensitive_variables()
@never_cache
@require_http_methods(["GET", "POST"])
def data_export(request):
    form = CurrentPasswordForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        account = request.user
        if account.check_password(form.cleaned_data["password"]):
            profile_data = {
                "phone": account.phone,
                "recovery_email": account.email,
                "display_name": account.display_name,
                "territory": account.territory_id,
                "date_joined": account.date_joined,
                "demo_verification_at": account.gosuslugi_linked_at,
            }
            log_committed("account.data_exported", user_id=account.pk, object_type="account", object_id=account.pk)
            return JsonResponse(profile_data, headers={"Content-Disposition": 'attachment; filename="profile.json"'})
        form.add_error("password", gettext("Неверный текущий пароль."))
    return render(request, "accounts/data_export.html", {"form": form})


@login_required
@sensitive_post_parameters()
@sensitive_variables()
@never_cache
@require_http_methods(["GET", "POST"])
def recovery_email(request):
    if settings.PUBLIC_DEMO:
        raise PermissionDenied
    form = RecoveryEmailForm(
        request.POST if request.method == "POST" else None,
        user=request.user, initial={"email": request.user.email},
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk, is_active=True)
                if user.check_password(form.cleaned_data["password"]):
                    user.email = form.cleaned_data["email"]
                    user.save(update_fields=["email"])
                    log_committed(
                        "account.recovery_email_changed", user_id=user.pk, object_type="account", object_id=user.pk,
                    )
                    messages.success(
                        request,
                        gettext("Почта для восстановления сохранена.") if user.email
                        else gettext("Почта для восстановления удалена."),
                    )
                    return redirect("accounts:profile")
                form.add_error("password", gettext("Неверный текущий пароль."))
        except IntegrityError as exc:
            if getattr(exc.__cause__, "sqlstate", None) != "23505" or _violated_constraint(exc) != EMAIL_CONSTRAINT:
                raise
            form.add_error("email", gettext("Эта почта уже привязана к другому аккаунту."))
    return render(request, "accounts/password_form.html", {
        "form": form, "heading": gettext("Почта для восстановления"), "submit_label": gettext("Сохранить почту"),
        "email_setup": True,
    })


@login_required
@sensitive_post_parameters()
@sensitive_variables()
@never_cache
@require_http_methods(["GET", "POST"])
def recovery_code(request):
    if settings.PUBLIC_DEMO:
        raise PermissionDenied
    form = CurrentPasswordForm(request.POST if request.method == "POST" else None)
    code = None
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk, is_active=True)
            if user.check_password(form.cleaned_data["password"]):
                code = token_urlsafe(32)
                user.recovery_code_hash = recovery_code_digest(user, code)
                user.save(update_fields=["recovery_code_hash"])
            else:
                form.add_error("password", gettext("Неверный текущий пароль."))
    return render(request, "accounts/password_form.html", {
        "form": form, "heading": gettext("Резервный код"), "submit_label": gettext("Создать код"),
        "recovery_setup": True, "issued_code": code,
    })


@sensitive_post_parameters()
@sensitive_variables()
@never_cache
@require_http_methods(["GET", "POST"])
def password_recover(request):
    if settings.PUBLIC_DEMO:
        raise PermissionDenied
    if request.user.is_authenticated:
        return redirect("accounts:profile")
    data = request.POST if request.method == "POST" else None
    form = RecoveryCredentialsForm(data)
    password_form = SetPasswordForm(None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = User.objects.select_for_update().filter(
                phone=form.cleaned_data["phone"], is_active=True,
            ).first()
            if user and constant_time_compare(
                user.recovery_code_hash, recovery_code_digest(user, form.cleaned_data["recovery_code"]),
            ):
                password_form = SetPasswordForm(user, data)
                if password_form.is_valid():
                    _save_new_password(password_form)
                    messages.success(request, gettext("Пароль восстановлен. Войдите с новым паролем."))
                    return redirect("accounts:login")
            else:
                form.add_error(None, gettext("Номер телефона или резервный код неверен."))
    return render(request, "accounts/password_form.html", {
        "form": form, "password_form": password_form,
        "heading": gettext("Восстановление пароля"), "submit_label": gettext("Установить новый пароль"),
    })


@login_required
@require_POST
def link_gosuslugi(request):
    link_gosuslugi_stub(request.user)
    messages.success(
        request, gettext("Госуслуги подключены в демонстрационном режиме. Теперь можно голосовать.")
    )
    return redirect(_next_url(request) or "accounts:profile")


@login_required
@never_cache
@require_GET
def notifications(request):
    entries = inbox(request.user).select_related(
        "status_event__initiative", "round__ballot__initiative",
    ).order_by("-available_at", "-pk")
    page = Paginator(entries, 20).get_page(request.GET.get("page"))
    return render(request, "accounts/notifications.html", {"page": page})


@login_required
@never_cache
@require_POST
def read_notification(request, pk):
    entries = inbox(request.user)
    entry = get_object_or_404(entries.only("pk"), pk=pk)
    entries.filter(pk=entry.pk, read_at__isnull=True).update(read_at=timezone.now())
    return redirect("accounts:notifications")
