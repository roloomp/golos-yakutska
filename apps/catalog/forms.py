from django import forms

from .models import Initiative, Territory


class InitiativeForm(forms.ModelForm):
    title = forms.CharField(label="Заголовок", max_length=200)
    description = forms.CharField(
        label="Описание", max_length=5000, widget=forms.Textarea(attrs={"rows": 7}),
    )

    class Meta:
        model = Initiative
        fields = ("title", "description", "territory", "latitude", "longitude")
        labels = {"territory": "Территория", "latitude": "Широта объекта", "longitude": "Долгота объекта"}
        help_texts = {"latitude": "Укажите координаты объекта вручную."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in ("territory", "latitude", "longitude"):
            self.fields[field].required = True


class CatalogFilter(forms.Form):
    q = forms.CharField(label="Поиск по заголовку и описанию", max_length=200, required=False)
    territory = forms.ModelChoiceField(
        label="Территория", empty_label="Все территории",
        queryset=Territory.objects.all(), required=False,
    )


class ModerationForm(forms.Form):
    action = forms.ChoiceField(
        widget=forms.HiddenInput,
        choices=(("publish", "Опубликовать"), ("return", "Вернуть на доработку")),
    )
    reason = forms.CharField(
        label="Причина возврата", max_length=1000, required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "return" and not cleaned.get("reason"):
            self.add_error("reason", "Укажите причину возврата.")
        return cleaned
