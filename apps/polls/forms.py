from django import forms
from django.utils import timezone

from apps.catalog.models import Initiative
from config.form_fields import SafeDateTimeField, SingleChoiceRadio


class VoteForm(forms.Form):
    option = forms.TypedChoiceField(
        label="Выберите один вариант",
        coerce=int,
        widget=SingleChoiceRadio,
        error_messages={"required": "Выберите один вариант.", "invalid_choice": "Недействительный вариант."},
    )

    def __init__(self, *args, options, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["option"].choices = [
            (option.pk, option.get_choice_display()) for option in options
        ]


class RulesForm(forms.Form):
    organizer_name = forms.CharField(label="Организатор", max_length=120)
    question = forms.CharField(label="Вопрос", max_length=250)
    purpose = forms.CharField(label="Зачем проводится", max_length=2000, widget=forms.Textarea)
    results_use = forms.CharField(label="Как используют итоги", max_length=2000, widget=forms.Textarea)
    starts_at = SafeDateTimeField(
        label="Начало (время Якутска)",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    ends_at = SafeDateTimeField(
        label="Окончание (время Якутска)",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("starts_at")
        end = cleaned.get("ends_at")
        if start and start <= timezone.now():
            self.add_error("starts_at", "Укажите время начала в будущем.")
        if start and end and start >= end:
            self.add_error("ends_at", "Окончание должно быть позже начала.")
        return cleaned


class DraftForm(RulesForm):
    field_order = ["initiative", "organizer_name", "question", "purpose", "results_use",
                   "starts_at", "ends_at", "demo_review"]
    initiative = forms.ModelChoiceField(
        label="Инициатива",
        queryset=Initiative.objects.filter(status=Initiative.Status.PUBLISHED).order_by("title", "pk"),
    )
    demo_review = forms.BooleanField(label="Подтверждаю, что тестовая проверка инициативы проведена")
