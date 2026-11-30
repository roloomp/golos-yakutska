# Запуск проекта локально

Всё работает на вашем компьютере: база данных в Docker, Django запускается обычной командой. Хостинга пока нет, публичной ссылки тоже.

## Что нужно установить

- **Docker Desktop.** На Windows нужен WSL 2. Для небольших команд и учебных проектов достаточно бесплатной версии.
- **Python 3.14** (у обоих разработчиков одна ветка версии, см. [decisions.md](../architecture/decisions.md)).
- **Git.**

Проверка: `docker --version`, `python --version`, `git --version` выводят версии. Если терминал не находит `docker`, откройте новое окно терминала (путь добавляется только в окна, открытые после установки) и убедитесь, что Docker Desktop запущен.

## Первый запуск

Команды для Windows cmd. В PowerShell отличается только активация окружения, на macOS и Linux ниже.

**1. Настройки.** Скопируйте `.env.example` в `.env` и заполните:

| Переменная | Что это |
|---|---|
| `POSTGRES_PASSWORD` | Пароль локальной базы. Придумайте любой, он нужен только вам |
| `DJANGO_SECRET_KEY` | Секретный ключ Django, у каждого свой |
| `DJANGO_DEBUG` | `1` для разработки. Если не задана, режим отладки выключен |
| `DJANGO_ALLOWED_HOSTS` | Разрешённые адреса сайта через запятую. Необязательна, по умолчанию `localhost,127.0.0.1` |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_HOST`, `POSTGRES_PORT` | Имя базы, пользователь, адрес, порт. Значения по умолчанию подходят, порт меняют, если 5432 занят |

Ключ получить так:

```
python -c "from django.core.management.utils import get_random_secret_key as g; print(g())"
```

Если в значении есть символ `#`, возьмите значение в двойные кавычки, иначе остаток строки превратится в комментарий. Файл `.env` в репозиторий не попадает, ключ и пароль никому не отправляйте.

**2. База данных.**

```
docker compose up -d db
docker compose ps
```

У службы `db` должен появиться статус `healthy` (сразу после запуска может быть `starting`, подождите полминуты). Остановка: `docker compose down`. Полный сброс данных: `docker compose down -v`.

**3. Окружение Python и зависимости (один раз).**

```
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
```

В начале строки терминала появится `(.venv)`.

**4. Миграции и запуск.**

```
python manage.py migrate
python manage.py runserver
```

Откройте <http://127.0.0.1:8000/admin/>. Страниц у проекта пока нет, поэтому на главной `/` будет ошибка 404, это нормально. Чтобы войти в админку, создайте суперпользователя: `python manage.py createsuperuser`.

### macOS и Linux

Вместо шага 3: `python3 -m venv .venv`, затем `source .venv/bin/activate`, затем `pip install -r requirements.txt`. Остальные команды те же.

### PowerShell

Активация: `.venv\Scripts\Activate.ps1`. Если PowerShell отказывается запускать скрипт, выполните один раз `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Каждый день

```
docker compose up -d db          (если база не запущена)
.venv\Scripts\activate.bat       (если окружение не активно)
python manage.py runserver
```

Проверки перед коммитом описаны в [testing.md](testing.md).

## Если что-то не работает

| Симптом | Что делать |
|---|---|
| `docker` не распознан | Откройте новое окно терминала. Если не помогло, запустите Docker Desktop и подождите, пока он включится, затем перезагрузите компьютер |
| Docker Desktop не стартует | Чаще всего выключена виртуализация в BIOS или не установлен WSL 2 |
| `docker compose up` просит `POSTGRES_PASSWORD` | Он не задан в `.env` |
| Django пишет, что не задана переменная | Заполните `DJANGO_SECRET_KEY` и `POSTGRES_PASSWORD` в `.env` |
| Ошибка подключения к базе | Проверьте `docker compose ps`, совпадение пароля и порта в `.env`. Пароль учитывается при первом создании тома: если вы его поменяли позже, выполните `docker compose down -v` и запустите заново |
| Порт 5432 занят | Поставьте другой `POSTGRES_PORT` (например, 5433) и перезапустите базу |
| Не получается войти по http | Должно быть `DJANGO_DEBUG=1`. Без него cookie требуют https |
| `pip` ставит пакеты не туда | Активируйте `.venv` заново и повторите установку |
