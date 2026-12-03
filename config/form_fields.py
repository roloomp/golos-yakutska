from datetime import UTC

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext


class SafeDateTimeField(forms.DateTimeField):
    def validate(self, value):
        super().validate(value)
        if value is not None and timezone.is_aware(value):
            try:
                # PostgreSQL stores the instant in UTC; templates display it in local time.
                timezone.localtime(value.astimezone(UTC))
            except OverflowError:
                raise ValidationError(gettext("Укажите дату и время в допустимом диапазоне."), code="invalid") from None


class SingleChoiceRadio(forms.RadioSelect):
    def value_from_datadict(self, data, files, name):
        if hasattr(data, "getlist") and len(data.getlist(name)) > 1:
            return None
        return super().value_from_datadict(data, files, name)
