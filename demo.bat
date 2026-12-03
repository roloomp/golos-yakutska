@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist .env (
  echo Заполните .env по инструкции в docs/development/setup.md.
  pause
  exit /b 1
)

docker compose up -d --wait db
if errorlevel 1 goto error

if not exist .venv\Scripts\python.exe (
  py -3.14 -m venv .venv
  if errorlevel 1 goto error
)

.venv\Scripts\python.exe -m pip install --disable-pip-version-check --upgrade pip==26.3
if errorlevel 1 goto error

.venv\Scripts\python.exe -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto error

set DJANGO_DEBUG=1
set PUBLIC_DEMO=0
set CATALOG_WRITE_ENABLED=1
set POLLS_WRITE_ENABLED=1
set AI_BACKEND=example
set DJANGO_PASSWORD_RESET_ORIGIN=http://127.0.0.1:8000

.venv\Scripts\python.exe manage.py migrate --noinput
if errorlevel 1 goto error

.venv\Scripts\python.exe manage.py seed_city_demo --accounts
if errorlevel 1 goto error

start "Письма для восстановления пароля" /min .venv\Scripts\python.exe manage.py send_password_reset_emails --loop

echo Откройте в браузере http://127.0.0.1:8000/
.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
goto end

:error
echo.
echo Запуск не удался, см. сообщение выше.
pause
exit /b 1

:end
