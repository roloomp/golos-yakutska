# Документация

Если вы впервые открыли проект, прочитайте [корневой README](../README.md), затем документы ниже в таком порядке. Читать всё подряд не нужно.

## Порядок чтения для нового разработчика

1. [product/overview.md](product/overview.md): что это, чем не является, роли, термины, два режима.
2. [product/requirements.md](product/requirements.md): что нужно сделать (с ID).
3. [architecture/overview.md](architecture/overview.md) и [architecture/data-model.md](architecture/data-model.md): как устроено, сущности, запись голоса.
4. [security/data-protection.md](security/data-protection.md): какие правила нельзя нарушать.
5. [product/roadmap.md](product/roadmap.md): что действительно сделано и что дальше.
6. [open-questions.md](open-questions.md): что ещё не решено и кто должен ответить.

## Продукт

| Документ | О чём |
|---|---|
| [product/overview.md](product/overview.md) | Назначение, сквозной сценарий, режимы, роли, условия кейса, термины |
| [product/requirements.md](product/requirements.md) | Требования с ID и источниками |
| [product/user-flows.md](product/user-flows.md) | Восемь экранов, состояния, карточка инициативы |
| [product/localization.md](product/localization.md) | Правила перевода, реестр русских строк |
| [product/business-model.md](product/business-model.md) | Девять блоков, гипотезы финансирования, метрики пользы |
| [product/roadmap.md](product/roadmap.md) | Этапы и статус |
| [product/brand.md](product/brand.md) | Стиль yakutskcity.ru и ограничения |

## Архитектура и безопасность

| Документ | О чём |
|---|---|
| [architecture/overview.md](architecture/overview.md) | Схема, технологии, приложения, инварианты, режимы |
| [architecture/data-model.md](architecture/data-model.md) | Сущности, статусы, ограничения БД, запись голоса, сид |
| [architecture/decisions.md](architecture/decisions.md) | Решения с причинами и таблица замен прежних положений |
| [architecture/ai.md](architecture/ai.md) | Что можно и нельзя с ИИ |
| [security/data-protection.md](security/data-protection.md) | Потоки данных, публичное и внутреннее, нормы для проверки (не юридическое заключение) |

## Разработка

[Чекпоинт и защита](development/checkpoint.md) — аудит, HTTP-маршруты и показ одного голоса на стенде.

| Документ | О чём |
|---|---|
| [development/setup.md](development/setup.md) | Установка и запуск, типичные проблемы |
| [development/conventions.md](development/conventions.md) | Правила кода, терминов, документации |
| [development/testing.md](development/testing.md) | Проверки, тесты защиты голоса, приёмочные сценарии |

## Источники и вопросы

| Документ | О чём |
|---|---|
| [open-questions.md](open-questions.md) | Нерешённые вопросы |
| [source/README.md](source/README.md) | Источники и их приоритет. Четыре документа менеджера в `source/manager-spec/` |
| [source/tz.md](source/tz.md) | Прежнее ТЗ (история) |
| [source/case-presentation.pdf](source/case-presentation.pdf) | Презентация кейсодателя |
| `../data/source/` | Данные кейсодателя, не редактируются |

Корень репозитория: [AGENTS.md](../AGENTS.md) для ИИ-агентов, [CONTRIBUTING.md](../CONTRIBUTING.md) для git.

## Где какой факт хранится

| Факт | Основное место |
|---|---|
| Алгоритм записи голоса, ограничения БД, коды | [data-model.md](architecture/data-model.md#запись-голоса) |
| Статусы инициативы и тура | [data-model.md](architecture/data-model.md#статусы-и-состояния) |
| Публичные и внутренние данные | [data-protection.md](security/data-protection.md#публичные-и-внутренние-данные) |
| Режимы демо и реального запуска | [data-protection.md](security/data-protection.md#два-режима-работы) |
| Тексты интерфейса | [localization.md](product/localization.md) |
| Прежние положения и чем заменены | [decisions.md](architecture/decisions.md#что-заменено-при-переходе-на-требования-менеджера-2026-11-30) |

## Для сдачи: техническая часть

Описание для разработчиков (технологии, роль ИИ в разработке, архитектура ИИ-части) собрано в [architecture/overview.md](architecture/overview.md) и [architecture/ai.md](architecture/ai.md).
