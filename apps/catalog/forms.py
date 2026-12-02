from uuid import uuid4

from django import forms

from config.form_fields import SafeDateTimeField

from .models import Category, CommentReport, Initiative, Territory
from .photos import MAX_PHOTOS, PhotoField


class InitiativeForm(forms.ModelForm):
    title = forms.CharField(label="Название инициативы", max_length=200)
    description = forms.CharField(
        label="Описание проблемы", max_length=5000, widget=forms.Textarea(attrs={"rows": 4}),
    )

    solution = forms.CharField(label="Предлагаемое решение", required=False, max_length=5000,
                               widget=forms.Textarea(attrs={"rows": 3}))
    photos = PhotoField(label="Добавить фото", required=False,
                        help_text="До четырёх файлов JPEG или PNG по 4 МиБ.")
    latitude = forms.DecimalField(
        label="Широта объекта", min_value=-90, max_value=90, max_digits=8, decimal_places=6,
        help_text="Выберите точку на карте или введите координаты вручную.",
    )
    longitude = forms.DecimalField(
        label="Долгота объекта", min_value=-180, max_value=180, max_digits=9, decimal_places=6,
    )

    class Meta:
        model = Initiative
        fields = (
            "title", "address", "territory", "category", "description", "solution",
            "latitude", "longitude", "citywide",
        )
        labels = {
            "territory": "Округ или населённый пункт",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["territory"].required = True

        if self.instance.pk:
            self.fields["remove_photos"] = forms.MultipleChoiceField(
                label="Удалить ранее добавленные фото", required=False,
                choices=[(str(pk), f"Фото {i}") for i, pk in enumerate(
                    self.instance.photos.order_by("pk").values_list("pk", flat=True), start=1)],
                widget=forms.CheckboxSelectMultiple,
            )
        if self.is_bound and self.data.get("action") == "submit":
            for field in ("address", "category", "solution"):
                self.fields[field].required = True

    def clean(self):
        cleaned = super().clean()
        if self.data.get("action", "") not in ("", "submit"):
            self.add_error(None, "Выберите, сохранить инициативу или отправить её на модерацию.")
        if self.instance.pk:
            remaining = self.instance.photos.exclude(pk__in=cleaned.get("remove_photos", [])).count()
            if remaining + len(cleaned.get("photos", [])) > MAX_PHOTOS:
                self.add_error("photos", "У инициативы может быть не более четырёх фотографий.")
        return cleaned


class CommentForm(forms.Form):
    text = forms.CharField(label="Ваш комментарий", max_length=1500,
                           widget=forms.Textarea(attrs={"rows": 3}))


class NewCommentForm(CommentForm):
    submission_id = forms.UUIDField(required=False, widget=forms.HiddenInput, initial=uuid4)


class EditCommentForm(CommentForm):
    revision = SafeDateTimeField(required=False, widget=forms.HiddenInput)


class ReviewCommentForm(forms.Form):
    action = forms.ChoiceField(choices=(("publish", "Одобрить"), ("reject", "Отклонить")))
    revision = SafeDateTimeField(required=False)


class CommentReportForm(forms.Form):
    reason = forms.CharField(label="Причина жалобы", max_length=1000, widget=forms.Textarea(attrs={"rows": 4}))


class ReviewCommentReportForm(forms.Form):
    status = forms.ChoiceField(choices=[
        (status, status.label) for status in (CommentReport.Status.PROCESSED, CommentReport.Status.REJECTED)
    ])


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


class ModerationForm(forms.Form):
    action = forms.ChoiceField(
        widget=forms.HiddenInput,
        choices=(("publish", "Опубликовать"), ("return", "Вернуть на доработку")),
    )
    submission_id = forms.IntegerField(required=False, min_value=1, widget=forms.HiddenInput)
    reason = forms.CharField(
        label="Причина решения (обязательна при возврате)", max_length=1000, required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "return" and not cleaned.get("reason"):
            self.add_error("reason", "Укажите причину возврата.")
        return cleaned
