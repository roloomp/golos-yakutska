#!/bin/sh
# Local presentation launcher for macOS and Linux.
set -eu
cd "$(dirname "$0")"
if [ ! -f .env ]; then
  echo 'Заполните .env по инструкции в docs/development/setup.md.'
  exit 1
fi
docker compose up -d --wait db
if [ ! -x .venv/bin/python ]; then
  python3.14 -m venv .venv
fi
.venv/bin/python -m pip install --disable-pip-version-check --upgrade pip==26.3
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
export DJANGO_DEBUG=1 PUBLIC_DEMO=0 CATALOG_WRITE_ENABLED=1 POLLS_WRITE_ENABLED=1 AI_BACKEND=example
export DJANGO_PASSWORD_RESET_ORIGIN=http://127.0.0.1:8000
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py seed_city_demo --accounts
echo 'Откройте в браузере http://127.0.0.1:8000/'
# Письма для восстановления пароля отправляет фоновая команда, пока работает сервер.
.venv/bin/python manage.py send_password_reset_emails --loop &
trap 'kill $! 2>/dev/null || true' EXIT
.venv/bin/python manage.py runserver 127.0.0.1:8000
