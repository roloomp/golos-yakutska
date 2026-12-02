from django import forms

from .models import Category, Initiative, Territory


class TerritoryFilter(forms.Form):
    territory = forms.ChoiceField(label="Территория", required=False)

    def __init__(self, request):
        params = request.GET.copy()
        params.setdefault("territory", getattr(request.user, "territory_id", "") or "")
        super().__init__(params)
        self.fields["territory"].choices = [
            ("", "Все территории"), ("citywide", "Общегородские"),
            *Territory.objects.values_list("pk", "name"),
        ]

    def apply(self, queryset, prefix=""):
        if not self.is_valid():
            return queryset.none()
        territory = self.cleaned_data["territory"]
        if territory == "citywide":
            return queryset.filter(**{prefix + "citywide": True})
        if territory:
            return queryset.filter(**{prefix + "territory_id": territory})
        return queryset


class CatalogFilter(TerritoryFilter):
    sort = forms.ChoiceField(
        label="Сортировка", required=False,
        choices=[
            ("", "Сначала новые"), ("oldest", "Сначала старые"),
            ("votes", "По числу голосов в опубликованных итогах"),
        ],
    )
    voting = forms.ChoiceField(
        label="Статус участия", required=False,
        choices=[("", "Все инициативы"), ("open", "Идёт голосование"), ("discussion", "Без активного голосования")],
    )
    q = forms.CharField(label="Поиск по заголовку и описанию", max_length=200, required=False)
    topic = forms.ModelChoiceField(
        label="Категория", required=False, queryset=Category.objects.all(), to_field_name="slug",
    )


class ModerationQueueFilter(forms.Form):
    status = forms.ChoiceField(
        label="Статус", required=False,
        choices=[
            (Initiative.Status.IN_MODERATION, Initiative.Status.IN_MODERATION.label),
            (Initiative.Status.NEEDS_REVISION, Initiative.Status.NEEDS_REVISION.label),
            (Initiative.Status.PUBLISHED, Initiative.Status.PUBLISHED.label),
        ],
    )
    q = forms.CharField(label="Поиск по названию, описанию и адресу", max_length=200, required=False)
    sort = forms.ChoiceField(
        label="Дата отправки", required=False,
        choices=[("", "Сначала ранние"), ("newest", "Сначала поздние")],
    )
