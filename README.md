# Голос Якутии

Проект кейса № 3 «Голос горожанина». Веб-платформа для жителей Якутска: инициатива → модерация → обсуждение → голосование → итоги и решение городской службы. Всё живёт в одной карточке. Интерфейс на русском и якутском.

**Статус:** старт проекта. Стек выбран: **Django** ([ADR 0001](docs/adr/0001-stack.md)), кода пока нет. Есть требования, данные кейсодателя, правила работы и план.
**Срок:** хакатон 28.11–05.12.2026.

## С чего читать

| Файл | Зачем |
|---|---|
| [docs/case-brief.md](docs/case-brief.md) | Условия кейсодателя и критерии оценки |
| [docs/tz.md](docs/tz.md) | Подробное техническое задание (кейс № 3) |
| [docs/tz-changes.md](docs/tz-changes.md) | Что изменилось относительно исходного ТЗ (стек Django) |
| [docs/tech-solution.md](docs/tech-solution.md) | Техническое описание для разработчиков: стек, workflow ИИ, LLM-инструменты, архитектура ИИ-решения |
| [docs/brand.md](docs/brand.md) | Стиль yakutskcity.ru: шаблон палитры и шрифтов (заполнить вручную) |
| [docs/data-contracts.md](docs/data-contracts.md) | Формат данных кейсодателя и что фиксируем в сиде |
| `data/source/` | Исходные JSON кейсодателя: районы, пример инициативы, пример голосования |
| [docs/architecture.md](docs/architecture.md) | Модули, сущности, жизненные циклы, инварианты. Не зависит от стека |
| [docs/glossary.md](docs/glossary.md) | Единые термины: инициатива, опрос, анкета и т.д. |
| [docs/open-questions.md](docs/open-questions.md) | Что надо решить до или во время разработки |
| [docs/roadmap.md](docs/roadmap.md) | Этапы и чеклисты по разделу 8 ТЗ |
| [docs/adr/](docs/adr/) | Архитектурные решения, в том числе выбор стека (Django) |
| [AGENTS.md](AGENTS.md) | Правила для ИИ-агентов и людей |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Как вести ветки, коммиты и PR |

## Что нужно показать на защите
Регистрация (заглушка «Госуслуг») → идея с ИИ и «До и после» → модерация → карта → комментарий → голосование → повторный голос отклонён → итоги и решение службы. Подробности в [docs/roadmap.md](docs/roadmap.md).

## Следующий шаг
Каркас Django создан (приложения `accounts`, `catalog`, `polls`). Дальше: решения по схеме данных, модели и миграции, сид кейсодателя (этап 0 в [docs/roadmap.md](docs/roadmap.md)). Нерешённые детали стека в [docs/open-questions.md](docs/open-questions.md).

## Запуск
Нужен Docker Desktop (на Windows с WSL 2).

**База данных (локально, в Docker):**
1. Скопируйте `.env.example` в `.env` и задайте `POSTGRES_PASSWORD`. Если порт 5432 занят, поменяйте `POSTGRES_PORT`.
2. Запуск: `docker compose up -d db`. Проверка: `docker compose ps`, у службы `db` должен появиться статус `healthy`.
3. Остановка: `docker compose down`. Полный сброс данных: `docker compose down -v`.

Решение и причины: [docs/adr/0002-local-postgres-docker.md](docs/adr/0002-local-postgres-docker.md).

**Django (после запуска базы).** Команды для Windows cmd, на macOS и Linux вместо активации `source .venv/bin/activate`.
1. Окружение, один раз: `python -m venv .venv`, затем `.venv\Scripts\activate.bat` и `pip install -r requirements.txt`. Версия Python 3.14 ([ADR 0003](docs/adr/0003-python-django-dependencies.md)).
2. В `.env` (шаблон `.env.example`) задайте `POSTGRES_PASSWORD` (тот же, что для Docker) и свой `DJANGO_SECRET_KEY`. Ключ получить командой `python -c "from django.core.management.utils import get_random_secret_key as g; print(g())"`. Для разработки `DJANGO_DEBUG=1`.
3. Применить миграции: `python manage.py migrate`.
4. Запустить сервер: `python manage.py runserver`, открыть `http://127.0.0.1:8000/admin/`.
5. Тесты: `python manage.py test`.

Пока в проекте нет страниц, на главной `/` будет ошибка 404, это нормально.
