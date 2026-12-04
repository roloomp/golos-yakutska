from django import forms
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.ai.moderation import PublicTextFormMixin
from config.form_fields import SafeDateTimeField, SingleChoiceRadio

from .models import Survey, SurveyResponse


class SurveyForm(PublicTextFormMixin, forms.ModelForm):
    public_fields = ("organizer_name", "purpose", "results_use")

    class Meta:
        model = Survey
        fields = ("organizer_name", "purpose", "results_use", "starts_at", "ends_at")
        field_classes = {field: SafeDateTimeField for field in ("starts_at", "ends_at")}
        widgets = {
            field: forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
            for field in ("starts_at", "ends_at")
        }

    def clean(self):
        data = super().clean()
        start, end = data.get("starts_at"), data.get("ends_at")
        if start and end and (end <= start or end <= timezone.now()):
            self.add_error("ends_at", gettext("Окончание должно быть в будущем и позже начала."))
        return data


class ResponseForm(forms.Form):
    answer = forms.ChoiceField(
        label=Survey.question, choices=SurveyResponse.Answer.choices, widget=SingleChoiceRadio,
        error_messages={"required": _("Выберите один ответ."), "invalid_choice": _("Выберите ответ из списка.")},
    )
