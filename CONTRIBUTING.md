# Как вносить изменения

## Ветки
- `main`: всегда рабочая и готовая к демонстрации.
- Рабочие ветки: `feat/<кратко>`, `fix/<кратко>`, `docs/<кратко>`.

## Коммиты
Формат: `тип: что и зачем`, например `feat: голос принимается только в интервале тура`.
Типы: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`. Коммиты небольшие, сообщение объясняет зачем.

## Pull request
1. В описании: что изменено и зачем, ссылка на ID требования из [docs/product/requirements.md](docs/product/requirements.md) (например, `VOTE-6`).
2. Проверки из [docs/development/testing.md](docs/development/testing.md) проходят, CI в pull request зелёный.
3. Документация обновлена, если изменились поведение, структура, команды или термины.
4. Если принято трудно откатываемое решение или добавлена зависимость, есть запись в [docs/architecture/decisions.md](docs/architecture/decisions.md).

Остальные правила разработки: [docs/development/conventions.md](docs/development/conventions.md).
