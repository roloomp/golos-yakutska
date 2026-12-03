"""Номер телефона: приведение к одному виду и проверка."""

import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

PHONE_EXAMPLE = "+7 914 111-00-01"


def normalize_phone(raw):
    """Приводит российский мобильный номер к виду +79141110001.

    Принимает +7…, 7…, 8… и 10 цифр без кода страны, пробелы, скобки и дефисы
    игнорирует. Если номер не подходит, поднимает ValidationError.
    """
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits[0] in "78":
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    if not re.fullmatch(r"79\d{9}", digits):
        raise ValidationError(
            gettext("Введите российский мобильный номер, например %(PHONE_EXAMPLE)s.")
            % {"PHONE_EXAMPLE": PHONE_EXAMPLE},
            code="invalid_phone",
        )
    return "+" + digits


def validate_phone(value):
    """Валидатор поля модели: номер должен приводиться к каноническому виду."""
    normalize_phone(value)
