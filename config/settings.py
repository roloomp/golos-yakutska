"""
Настройки Django для проекта «Голос Якутии».

Секреты и параметры базы читаются из файла .env (шаблон: .env.example).
Решения и причины: docs/architecture/decisions.md.
"""

import os
from pathlib import Path

import django.conf.locale
from django.core.exceptions import ImproperlyConfigured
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


# --- Безопасность ---------------------------------------------------------

SECRET_KEY = env("DJANGO_SECRET_KEY", required=True)

# Режим отладки выключен по умолчанию. Для разработки в .env: DJANGO_DEBUG=1
DEBUG = env("DJANGO_DEBUG", "0") == "1"

ALLOWED_HOSTS = [
    host.strip()
    for host in env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

# Сессия в cookie: HttpOnly и SameSite всегда, Secure когда не режим отладки
# (локально по http в режиме отладки Secure выключен, иначе вход не заработает).
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG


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
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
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
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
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
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# --- Язык и время ---------------------------------------------------------

# Якутского языка в наборе Django нет, поэтому код sah описываем вручную.
# Переводов самого Django (формы, админка) для sah нет, там показывается русский.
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

# Время хранится с часовым поясом, сравнения интервалов идут на сервере.
USE_TZ = True
TIME_ZONE = "Asia/Yakutsk"


# Запись инициатив, модерация и голосование включаются в контролируемом контуре.
CATALOG_WRITE_ENABLED = env("CATALOG_WRITE_ENABLED", "0") == "1"
POLLS_WRITE_ENABLED = env("POLLS_WRITE_ENABLED", "0") == "1"


# --- Статические файлы ----------------------------------------------------

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
