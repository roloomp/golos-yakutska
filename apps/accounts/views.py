from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import PhoneAuthenticationForm, RegistrationForm, TerritoryPreferenceForm
from .notifications import inbox
from .services import link_gosuslugi_stub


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
    redirect_authenticated_user = True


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
            except IntegrityError as exc:
                if getattr(exc.__cause__, "sqlstate", None) != "23505":
                    raise
                form.add_error("phone", "Этот номер уже зарегистрирован.")
            else:
                login(request, user)
                messages.success(request, "Аккаунт создан.")
                return redirect(_next_url(request) or "accounts:profile")
    else:
        form = RegistrationForm()
    return render(request, "accounts/register.html", {"form": form, "next": _next_url(request)})


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def profile(request):
    form = TerritoryPreferenceForm(
        request.POST if request.method == "POST" else None, instance=request.user,
    )
    if request.method == "POST" and form.is_valid():
        request.user.save(update_fields=["territory"])
        messages.success(request, "Округ сохранён.")
        return redirect(_next_url(request) or "accounts:profile")
    return render(request, "accounts/profile.html", {"next": _next_url(request), "form": form})


@login_required
@require_POST
def link_gosuslugi(request):
    link_gosuslugi_stub(request.user)
    messages.success(
        request, "Госуслуги подключены в демонстрационном режиме. Теперь можно голосовать."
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
