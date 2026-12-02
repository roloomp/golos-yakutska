"""Подсказки для нового черновика. Модели передаётся только тема справочника."""
import json
from http.client import HTTPConnection, HTTPException

from django.conf import settings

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
    connection = HTTPConnection("127.0.0.1", 11434, timeout=5)
    body = json.dumps({
        "model": settings.AI_MODEL, "stream": False,
        "prompt": f"Предложи короткий шаблон инициативы на русском. Тема — {category.name}. "
                  "Без имён, адресов и обещаний выполнения работ.",
        "options": {"num_predict": 180},
    })
    try:
        connection.request("POST", "/api/generate", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise SuggestionUnavailable
        raw = response.read(16385)
        if len(raw) > 16384:
            raise SuggestionUnavailable
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("done") is not True:
            raise SuggestionUnavailable
        text = data.get("response")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise SuggestionUnavailable
        return text.strip()
    except (HTTPException, OSError, ValueError) as exc:
        raise SuggestionUnavailable from exc
    finally:
        connection.close()
