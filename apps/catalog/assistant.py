"""Подсказки для нового черновика. Модели передаётся только тема справочника."""
from django.conf import settings

from apps.ai.ollama import OllamaClient, OllamaError

EXAMPLES = {
    "light": (
        "Предлагаю установить освещение вдоль пешеходной дорожки. "
        "В первую очередь стоит осветить повороты и подходы к подъездам."
    ),
    "play": (
        "Предлагаю обновить игровое оборудование и покрытие площадки. "
        "Место для малышей можно разместить рядом со скамейками."
    ),
    "yards": (
        "Предлагаю обустроить место для отдыха во дворе и оставить свободный проход к подъездам."
    ),
    "transport": (
        "Предлагаю улучшить подход к переходу и сделать его заметнее для водителей и пешеходов."
    ),
    "spaces": (
        "Предлагаю поставить скамейки на прогулочном маршруте и сохранить свободный проход для колясок."
    ),
    "other": (
        "Предлагаю улучшить городской объект. "
        "Опишите, кому это поможет и как жители смогут оценить результат."
    ),
}


class SuggestionUnavailable(Exception):
    pass


def suggest(category):
    if settings.AI_BACKEND == "example":
        return EXAMPLES.get(category.slug, EXAMPLES["other"])
    if settings.AI_BACKEND != "local":
        raise SuggestionUnavailable
    try:
        client = OllamaClient(
            base_url=settings.OLLAMA_BASE_URL,
            model=settings.AI_MODEL,
            connect_timeout=settings.OLLAMA_CONNECT_TIMEOUT,
            request_timeout=settings.OLLAMA_REQUEST_TIMEOUT,
        )
        return client.generate(
            f"Предложи короткий шаблон инициативы на русском. Тема — {category.name}. "
            "Без имён, адресов и обещаний выполнения работ.",
            max_tokens=180,
        )
    except OllamaError as exc:
        raise SuggestionUnavailable from exc
