"""
Настройки Django для проекта «Голос Якутии».

Секреты и параметры базы читаются из файла .env (шаблон: .env.example).
Решения и причины: docs/architecture/decisions.md.
"""

import os
import re
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit

import django.conf.locale
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import URLValidator
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def env(name, default=None, required=False):
    """Значение переменной окружения. Для обязательных без значения даёт понятную ошибку."""
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(
            f"Не задана переменная {name}. Скопируйте .env.example в .env и заполните её."
        )
    return value


def env_list(name, default=""):
    return [value.strip() for value in env(name, default).split(",") if value.strip()]


def trusted_csrf_origins():
    origins = []
    validate_https = URLValidator(schemes=["https"])
    for origin in env_list("DJANGO_CSRF_TRUSTED_ORIGINS"):
        try:
            validate_https(origin)
            parts = urlsplit(origin)
            port = parts.port
            if parts.username is not None or "*" in parts.netloc or origin != f"https://{parts.netloc}":
                raise ValueError
        except (ValidationError, ValueError):
            raise ImproperlyConfigured(
                "DJANGO_CSRF_TRUSTED_ORIGINS должен содержать точные HTTPS-адреса без путей и подстановок."
            ) from None
        authority = parts.netloc.lower()
        if port == 443:
            authority = authority.rsplit(":", 1)[0]
        origins.append(f"https://{authority}")
    return origins


# --- Безопасность ---------------------------------------------------------

SECRET_KEY = env("DJANGO_SECRET_KEY", required=True)

# Режим отладки выключен по умолчанию. Для разработки в .env: DJANGO_DEBUG=1
DEBUG = env("DJANGO_DEBUG", "0") == "1"

# Запись инициатив, модерация и голосование включаются в контролируемом контуре.
PUBLIC_DEMO = env("PUBLIC_DEMO", "0" if DEBUG else "1") == "1"
CATALOG_WRITE_ENABLED = not PUBLIC_DEMO and env("CATALOG_WRITE_ENABLED", "0") == "1"
POLLS_WRITE_ENABLED = not PUBLIC_DEMO and env("POLLS_WRITE_ENABLED", "0") == "1"

ALLOWED_HOSTS = [host.lower() for host in env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")]
if not DEBUG and (not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS):
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS должен содержать разрешённые хосты без общего шаблона «*».")
CSRF_TRUSTED_ORIGINS = trusted_csrf_origins()

# Сессия в cookie: HttpOnly и SameSite всегда, Secure когда не режим отладки
# (локально по http в режиме отладки Secure выключен, иначе вход не заработает).
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "config.errors.csrf_failure"
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else 31_536_000
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG and env("DJANGO_HSTS_INCLUDE_SUBDOMAINS", "0") == "1"
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https") if env("DJANGO_TRUST_PROXY_HTTPS", "0") == "1" else None
)
USE_X_FORWARDED_HOST = False
TUNNEL_ACCESS_PASSWORD = ""

for tunnel_host in ALLOWED_HOSTS:
    domain = tunnel_host.rstrip(".")
    if domain == "trycloudflare.com" or domain.endswith(".trycloudflare.com"):
        if (
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.trycloudflare\.com", tunnel_host)
            or any(host.startswith(".") or "*" in host for host in ALLOWED_HOSTS)
        ):
            raise ImproperlyConfigured("В DJANGO_ALLOWED_HOSTS укажите точный хост из вывода Cloudflare Quick Tunnel.")
        if DEBUG or SECURE_PROXY_SSL_HEADER is None:
            raise ImproperlyConfigured(
                "Cloudflare Quick Tunnel требует DJANGO_DEBUG=0 и DJANGO_TRUST_PROXY_HTTPS=1."
            )
        if f"https://{tunnel_host}" not in CSRF_TRUSTED_ORIGINS:
            raise ImproperlyConfigured(
                "Добавьте HTTPS-адрес Cloudflare Quick Tunnel в DJANGO_CSRF_TRUSTED_ORIGINS."
            )
        if not PUBLIC_DEMO:
            TUNNEL_ACCESS_PASSWORD = env("DJANGO_TUNNEL_ACCESS_PASSWORD", required=True)

# HSTS is host-only until every subdomain is ready. Browser preload is an operator decision.
SILENCED_SYSTEM_CHECKS = ["security.W021"]
if not SECURE_HSTS_INCLUDE_SUBDOMAINS:
    SILENCED_SYSTEM_CHECKS.append("security.W005")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"event": {"()": "config.audit.EventFormatter"}},
    "filters": {"important": {"()": "config.audit.FrameworkEventFilter"}},
    "handlers": {
        "events": {
            "class": "logging.StreamHandler", "formatter": "event", "filters": ["important"],
        },
    },
    "loggers": {
        "golos": {"handlers": ["events"], "level": "INFO", "propagate": False},
        "django": {"handlers": ["events"], "level": "WARNING", "propagate": False},
        "django.server": {"handlers": ["events"], "level": "INFO", "propagate": False},
    },
}


# --- Приложения -----------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Приложения проекта, лежат в apps/ (см. docs/architecture/overview.md)
    "apps.accounts",
    "apps.catalog",
    "apps.decisions",
    "apps.polls",
    "apps.surveys",
]

MIDDLEWARE = [
    "config.security.BrowserSecurity",
    "django.middleware.security.SecurityMiddleware",
    "config.localization.InterfaceLocale",
    "config.security.TunnelAccess",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "config.errors.ErrorResponses",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "config.limits.RequestLimits",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

# --- Пользователи и вход --------------------------------------------------
# Своя модель пользователя (вход по телефону) задаётся до первой миграции.
AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "accounts:profile"
LOGOUT_REDIRECT_URL = "accounts:login"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "libraries": {"interface_language": "config.language_tags"},
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "apps.accounts.context_processors.registration",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# --- База данных (PostgreSQL в Docker, см. docs/architecture/decisions.md) --

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", "golos"),
        "USER": env("POSTGRES_USER", "golos"),
        "PASSWORD": env("POSTGRES_PASSWORD", required=True),
        "HOST": env("POSTGRES_HOST", "localhost"),
        "PORT": env("POSTGRES_PORT", "5432"),
    }
}


# --- Пароли ---------------------------------------------------------------

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
        "OPTIONS": {"user_attributes": ("phone", "email", "display_name")},
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

PASSWORD_RESET_TIMEOUT = int(env("DJANGO_PASSWORD_RESET_TIMEOUT", "3600"))
PASSWORD_RESET_ORIGIN = "" if PUBLIC_DEMO else env("DJANGO_PASSWORD_RESET_ORIGIN", "")
if PASSWORD_RESET_ORIGIN:
    reset_origin = urlsplit(PASSWORD_RESET_ORIGIN)
    if (
        reset_origin.scheme not in ({"http", "https"} if DEBUG else {"https"})
        or not reset_origin.hostname
        or reset_origin.username is not None
        or reset_origin.path or reset_origin.query or reset_origin.fragment
    ):
        raise ImproperlyConfigured("DJANGO_PASSWORD_RESET_ORIGIN должен содержать только схему и хост сайта.")
if PASSWORD_RESET_TIMEOUT <= 0:
    raise ImproperlyConfigured("DJANGO_PASSWORD_RESET_TIMEOUT должен быть больше нуля.")

EMAIL_BACKEND = env("DJANGO_EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("DJANGO_EMAIL_HOST", "localhost")
EMAIL_PORT = int(env("DJANGO_EMAIL_PORT", "25"))
EMAIL_HOST_USER = env("DJANGO_EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("DJANGO_EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env("DJANGO_EMAIL_USE_TLS", "0") == "1"
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = env("DJANGO_DEFAULT_FROM_EMAIL", "webmaster@localhost")

# --- Язык и время ---------------------------------------------------------

# Якутского языка в наборе Django нет, поэтому код sah описываем вручную.
django.conf.locale.LANG_INFO = dict(
    django.conf.locale.LANG_INFO,
    sah={
        "bidi": False,
        "code": "sah",
        "name": "Sakha",
        "name_local": "саха тыла",
    },
)

LANGUAGE_CODE = "ru"

LANGUAGES = [
    ("ru", "Русский"),
    ("sah", "Саха тыла"),
]

USE_I18N = True
LOCALE_PATHS = [BASE_DIR / "locale"]

# Время хранится с часовым поясом, сравнения интервалов идут на сервере.
USE_TZ = True
TIME_ZONE = "Asia/Yakutsk"


# --- Статические файлы ----------------------------------------------------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 100
DATA_UPLOAD_MAX_NUMBER_FILES = 4
DATABASES["default"]["OPTIONS"] = {
    "connect_timeout": 5,
    "options": "-c statement_timeout=15000 -c lock_timeout=5000",
}
MAP_LOCAL_FALLBACK = env("MAP_LOCAL_FALLBACK", "1") == "1"
YANDEX_TILES_API_KEY = env("YANDEX_TILES_API_KEY", "").strip()
YANDEX_GEOCODER_API_KEY = env("YANDEX_GEOCODER_API_KEY", "").strip()

AI_BACKEND = "off" if PUBLIC_DEMO else env("AI_BACKEND", "off")
MODERATION_OLLAMA = env("MODERATION_OLLAMA", "1" if AI_BACKEND == "local" else "0") == "1"
if AI_BACKEND not in {"off", "example", "local"}:
    raise ImproperlyConfigured("Проверьте AI_BACKEND.")
AI_MODEL = env("AI_MODEL", "").strip() or "YandexGPT-5-Lite-8B-instruct-GGUF:Q4_K_M"
OLLAMA_BASE_URL = env("OLLAMA_BASE_URL", "http://localhost:11434")


def ollama_timeout(name, default):
    try:
        seconds = float(env(name, default))
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} должен содержать время в секундах.") from exc
    if not isfinite(seconds) or seconds <= 0:
        raise ImproperlyConfigured(f"{name} должен быть положительным конечным числом секунд.")
    return seconds


OLLAMA_CONNECT_TIMEOUT = ollama_timeout("OLLAMA_CONNECT_TIMEOUT", "5")
OLLAMA_REQUEST_TIMEOUT = ollama_timeout("OLLAMA_REQUEST_TIMEOUT", "60")
