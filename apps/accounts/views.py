from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST

from .forms import PhoneAuthenticationForm, RegistrationForm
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


@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect(_next_url(request) or "accounts:profile")
    if request.method == "POST":
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, "Аккаунт создан.")
            return redirect(_next_url(request) or "accounts:profile")
    else:
        form = RegistrationForm()
    return render(request, "accounts/register.html", {"form": form, "next": _next_url(request)})


@login_required
def profile(request):
    return render(request, "accounts/profile.html", {"next": _next_url(request)})


@login_required
@require_POST
def link_gosuslugi(request):
    link_gosuslugi_stub(request.user)
    messages.success(
        request, "Госуслуги подключены в демонстрационном режиме. Теперь можно голосовать."
    )
    return redirect(_next_url(request) or "accounts:profile")
