#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
venv=${GOLOS_VENV:-.venv-wsl}
python="$venv/bin/python"
port=${GOLOS_PORT:-8000}

case "${1:-}" in
  local)
    if (( $# != 1 )); then
      printf 'Использование: bash run-wsl.sh local\n' >&2
      exit 2
    fi
    export PUBLIC_DEMO=0 DJANGO_DEBUG=1 DJANGO_TRUST_PROXY_HTTPS=0
    export DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1 DJANGO_CSRF_TRUSTED_ORIGINS=
    export CATALOG_WRITE_ENABLED=1 POLLS_WRITE_ENABLED=1
    export AI_BACKEND="${AI_BACKEND:-example}"
    export DJANGO_PASSWORD_RESET_ORIGIN="http://127.0.0.1:$port"
    ;;
  public|remote)
    if [[ $# != 2 || ! "${2:-}" =~ ^https://([a-z0-9-]+\.trycloudflare\.com)/?$ ]]; then
      printf 'Использование: bash run-wsl.sh %s https://ВАШ-ХОСТ.trycloudflare.com\n' "$1" >&2
      exit 2
    fi
    export DJANGO_ALLOWED_HOSTS="${BASH_REMATCH[1]}"
    export DJANGO_CSRF_TRUSTED_ORIGINS="https://$DJANGO_ALLOWED_HOSTS"
    export DJANGO_DEBUG=0 DJANGO_TRUST_PROXY_HTTPS=1 DJANGO_HSTS_INCLUDE_SUBDOMAINS=0
    if [[ "$1" == remote ]]; then
      export PUBLIC_DEMO=0 CATALOG_WRITE_ENABLED=1 POLLS_WRITE_ENABLED=1
      export AI_BACKEND="${AI_BACKEND:-local}"
      export DJANGO_PASSWORD_RESET_ORIGIN="$DJANGO_CSRF_TRUSTED_ORIGINS"
    else
      export PUBLIC_DEMO=1 CATALOG_WRITE_ENABLED=0 POLLS_WRITE_ENABLED=0 AI_BACKEND=off
    fi
    ;;
  *)
    printf 'Использование: bash run-wsl.sh local | {public|remote} HTTPS-АДРЕС\n' >&2
    exit 2
    ;;
esac

if [[ ! -x "$python" ]] || ! "$python" -c 'import django' >/dev/null 2>&1; then
  printf 'Создайте окружение .venv-wsl по docs/development/instruction.md.\n' >&2
  exit 1
fi

# Письма для восстановления пароля отправляются фоновой командой, пока работает сервер.
start_mailer() {
  "$python" manage.py send_password_reset_emails --loop &
  mailer=$!
  trap 'kill "$mailer" 2>/dev/null || true' EXIT
}

"$python" manage.py migrate --check
if [[ "$1" == local ]]; then
  start_mailer
  "$python" manage.py runserver "127.0.0.1:$port"
  exit
fi

"$python" manage.py check --deploy --fail-level WARNING
"$python" manage.py collectstatic --noinput
if [[ "$1" == remote ]]; then
  start_mailer
fi
"$venv/bin/granian" --interface wsgi --host 127.0.0.1 --port "$port" \
  --static-path-route /static --static-path-mount staticfiles config.wsgi:application
