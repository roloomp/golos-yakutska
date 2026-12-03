# Голос Якутска

## Открыть прототип для презентации

В настроенном локальном проекте на macOS запустите `./demo.command`, затем откройте <http://127.0.0.1:8000/>. [Настройка, тестовые роли и сценарий показа](docs/development/setup.md#показ-прототипа).

Веб-платформа, где жители Якутска предлагают улучшения городской среды, обсуждают их и голосуют. Проект делается для трека № 3 «Голос горожанина» хакатона (28.11–05.12.2026).

## Какую проблему решает

Жителю трудно понять, куда обратиться с идеей и что с ней стало, а городу — что действительно важно людям. Платформа связывает их одной карточкой: инициатива проходит модерацию и обсуждение, затем голосование, а итоги, решение городской службы и отчёт о работах показываются в ней же отдельными блоками.

## Целевой сценарий

**Регистрация → инициатива с фото и точкой на карте → модерация → опубликованная карточка → обсуждение и тестовая проверка → голосование → итоги.** Обязательная проверка: повторный голос с другого устройства не создаёт вторую запись.

Гарантия защиты: «один аккаунт — один голос в туре». Она не подтверждает личность. Платформа не официальный канал обращений, а победа в голосовании не гарантирует работ. Подробнее в [docs/product/overview.md](docs/product/overview.md).

[Техническая защита и путь голоса](docs/development/checkpoint.md) · [Фактическая схема БД](docs/architecture/data-model.md#фактическая-схема-postgresql)

## Стадия

Работают аккаунты, [каталог инициатив](docs/development/setup.md#каталог-и-модерация) на `/initiatives/` и демонстрационное голосование в карточках инициатив. Статус смежных этапов указан в [roadmap](docs/product/roadmap.md).

Два режима работы: публичное демо на вымышленных данных и запуск с реальными пользователями. Второй заблокирован юридическими и организационными вопросами ([docs/security/data-protection.md](docs/security/data-protection.md)). Проект не заявляет соответствия законодательству, правовая проверка не проводилась.

## Технологии

Python 3.14, Django 5.2, PostgreSQL 17 (в Docker), серверные шаблоны и HTMX. Выбор команды, менеджером ещё не подтверждён ([docs/architecture/decisions.md](docs/architecture/decisions.md)). Интерфейс на русском. Якутские тексты ожидают перевода.

## Быстрый запуск

Нужны Docker Desktop, Python 3.14 и Git. Команды для Windows cmd, остальные системы и разбор проблем в [docs/development/setup.md](docs/development/setup.md).

```
copy .env.example .env
docker compose up -d db
python -m venv .venv
.venv\Scripts\activate.bat
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

До запуска откройте `.env` и задайте `POSTGRES_PASSWORD` и `DJANGO_SECRET_KEY` (как получить ключ, написано в [docs/development/setup.md](docs/development/setup.md)). Админка: <http://127.0.0.1:8000/admin/>. Готового логина и пароля нет: суперпользователя нужно создать командой `python manage.py createsuperuser`, подробности в [docs/development/setup.md](docs/development/setup.md#вход-в-админку).

## Структура репозитория

```
apps/           Django-приложения (accounts, catalog, decisions, polls, surveys)
config/         настройки Django
data/source/    исходные данные кейсодателя, не редактируются
docs/           документация
```

## Документация

<<<<<<< Updated upstream
Начните с [docs/README.md](docs/README.md): там порядок чтения для нового разработчика и навигация. Правила работы с git в [CONTRIBUTING.md](CONTRIBUTING.md), инструкции для ИИ-агентов в [AGENTS.md](AGENTS.md), нерешённые вопросы в [docs/open-questions.md](docs/open-questions.md).
=======
Начните с [docs/README.md](docs/README.md). Правила работы с git: [CONTRIBUTING.md](CONTRIBUTING.md). Для ИИ-агентов: [AGENTS.md](AGENTS.md).

[Визуальная проверка интерфейса и снимки до и после](docs/ui-review/README.md)
>>>>>>> Stashed changes
