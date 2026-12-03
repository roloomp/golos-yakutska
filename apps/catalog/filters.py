from django import forms
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from .models import Category, Initiative, Territory


class TerritoryFilter(forms.Form):
    territory = forms.ChoiceField(label=_("Территория"), required=False)

    def __init__(self, request):
        params = request.GET.copy()
        params.setdefault("territory", getattr(request.user, "territory_id", "") or "")
        super().__init__(params)
        self.fields["territory"].choices = [
            ("", gettext("Все территории")), ("citywide", gettext("Общегородские")),
            *((pk, gettext(name)) for pk, name in Territory.objects.values_list("pk", "name")),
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
    kind = forms.ChoiceField(
        label=_("Тип инициативы"), required=False, choices=[("", _("Все типы")), *Initiative.Kind.choices],
    )
    sort = forms.ChoiceField(
        label=_("Сортировка"), required=False,
        choices=[
            ("", _("Сначала новые")), ("oldest", _("Сначала старые")),
            ("votes", _("По числу голосов в опубликованных итогах")),
        ],
    )
    voting = forms.ChoiceField(
        label=_("Статус участия"), required=False,
        choices=[
            ("", _("Все инициативы")),
            ("open", _("Идёт голосование")),
            ("discussion", _("Без активного голосования")),
        ],
    )
    q = forms.CharField(label=_("Поиск по заголовку и описанию"), max_length=200, required=False)
    topic = forms.ModelChoiceField(
        label=_("Категория"), required=False, queryset=Category.objects.all(), to_field_name="slug",
    )


class ModerationQueueFilter(forms.Form):
    status = forms.ChoiceField(
        label=_("Статус"), required=False,
        choices=[
            (Initiative.Status.IN_MODERATION, Initiative.Status.IN_MODERATION.label),
            (Initiative.Status.NEEDS_REVISION, Initiative.Status.NEEDS_REVISION.label),
            (Initiative.Status.PUBLISHED, Initiative.Status.PUBLISHED.label),
        ],
    )
    q = forms.CharField(label=_("Поиск по названию, описанию и адресу"), max_length=200, required=False)
    sort = forms.ChoiceField(
        label=_("Дата отправки"), required=False,
        choices=[("", _("Сначала ранние")), ("newest", _("Сначала поздние"))],
    )
