from uuid import uuid4

from django import forms
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.ai.moderation import INITIATIVE_FIELDS, PublicTextFormMixin
from config.form_fields import SafeDateTimeField, SingleChoiceRadio

from .models import CommentReport, Initiative
from .photos import MAX_PHOTOS, PhotoField


class InitiativeForm(PublicTextFormMixin, forms.ModelForm):
    public_fields = INITIATIVE_FIELDS

    field_order = ("kind", "title", "category", "description", "solution", "territory", "address",
                   "latitude", "longitude", "citywide", "photos")
    title = forms.CharField(
        label=_("Название инициативы"), max_length=200,
        widget=forms.TextInput(attrs={"placeholder": _("Кратко опишите предложение")}),
    )
    description = forms.CharField(
        label=_("Описание проблемы"), max_length=5000, widget=forms.Textarea(attrs={"rows": 4}),
    )

    solution = forms.CharField(label=_("Предлагаемое решение"), required=False, max_length=5000,
                               widget=forms.Textarea(attrs={"rows": 3}))
    photos = PhotoField(label=_("Добавить фото"), required=False,
                        help_text=_("До четырёх файлов JPEG или PNG по 4 МиБ."))
    latitude = forms.DecimalField(
        label=_("Широта объекта"), min_value=-90, max_value=90, max_digits=8, decimal_places=6,
        widget=forms.HiddenInput,
    )
    longitude = forms.DecimalField(
        label=_("Долгота объекта"), min_value=-180, max_value=180, max_digits=9, decimal_places=6,
        widget=forms.HiddenInput,
    )

    class Meta:
        model = Initiative
        fields = (
            "kind", "title", "category", "territory", "address", "latitude", "longitude",
            "description", "solution", "citywide",
        )
        labels = {
            "territory": _("Округ или населённый пункт"),
        }
        help_texts = {
            "kind": _(
                "Локальная — повседневная задача, например убрать наледь у остановки. "
                "Масштабная — проект для конкурса, например обустроить общественное пространство."
            ),
            "citywide": _(
                "Отметьте, если предложение касается всего Якутска, например сети велодорожек. "
                "На карте укажите место, связанное с предложением."
            ),
        }
        widgets = {
            "address": forms.TextInput(attrs={"placeholder": _("Улица, дом или ориентир")}),
            "kind": SingleChoiceRadio,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        kind = self.fields["kind"]
        kind.required = not self.instance.pk or bool(self.instance.kind)
        choices = [
            (Initiative.Kind.LOCAL, _("Локальная инициатива")),
            (Initiative.Kind.CONTEST, _("Масштабная инициатива (конкурсная)")),
        ]
        kind.choices = choices if kind.required else [("", _("Тип пока не выбран")), *choices]
        self.fields["territory"].required = True
        self.fields["territory"].empty_label = gettext("Выберите округ или населённый пункт")
        self.fields["category"].empty_label = gettext("Выберите категорию")

        if self.instance.pk:
            self.fields["remove_photos"] = forms.MultipleChoiceField(
                label=gettext("Удалить ранее добавленные фото"), required=False,
                choices=[(str(pk), gettext("Фото %(i)s") % {"i": i}) for i, pk in enumerate(
                    self.instance.photos.order_by("pk").values_list("pk", flat=True), start=1)],
                widget=forms.CheckboxSelectMultiple,
            )
        if self.is_bound and self.data.get("action") == "submit":
            for field in ("address", "category", "solution"):
                self.fields[field].required = True

    def clean(self):
        cleaned = super().clean()
        if self.data.get("action", "") not in ("", "submit"):
            self.add_error(None, gettext("Выберите, сохранить инициативу или отправить её на модерацию."))
        if self.instance.pk:
            remaining = self.instance.photos.exclude(pk__in=cleaned.get("remove_photos", [])).count()
            if remaining + len(cleaned.get("photos", [])) > MAX_PHOTOS:
                self.add_error("photos", gettext("У инициативы может быть не более четырёх фотографий."))
        return cleaned


class InitiativeCorrectionForm(PublicTextFormMixin, forms.Form):
    public_fields = ("title", "description", "solution")

    title = forms.CharField(label=_("Название инициативы"), max_length=200)
    description = forms.CharField(
        label=_("Описание проблемы"), max_length=5000, widget=forms.Textarea(attrs={"rows": 4}),
    )
    solution = forms.CharField(
        label=_("Предлагаемое решение"), required=False, max_length=5000, widget=forms.Textarea(attrs={"rows": 3}),
    )
    reason = forms.CharField(
        label=_("Зачем нужно исправление"), max_length=1000, widget=forms.Textarea(attrs={"rows": 3}),
    )


class CorrectionReviewForm(forms.Form):
    action = forms.ChoiceField(
        widget=forms.HiddenInput, choices=(("approve", _("Одобрить и опубликовать")), ("reject", _("Отклонить"))),
    )
    reason = forms.CharField(
        label=_("Причина решения (обязательна при отклонении)"), required=False, max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "reject" and not cleaned.get("reason"):
            self.add_error("reason", gettext("Укажите причину отклонения."))
        return cleaned


class CommentForm(PublicTextFormMixin, forms.Form):
    public_fields = ("text",)

    text = forms.CharField(label=_("Ваш комментарий"), max_length=1500,
                           widget=forms.Textarea(attrs={"rows": 3}))


class NewCommentForm(CommentForm):
    submission_id = forms.UUIDField(required=False, widget=forms.HiddenInput, initial=uuid4)


class EditCommentForm(CommentForm):
    revision = SafeDateTimeField(required=False, widget=forms.HiddenInput)


class ReviewCommentForm(forms.Form):
    action = forms.ChoiceField(choices=(("publish", _("Одобрить")), ("reject", _("Отклонить"))))
    revision = SafeDateTimeField(required=False)


class CommentReportForm(forms.Form):
    reason = forms.CharField(label=_("Причина жалобы"), max_length=1000, widget=forms.Textarea(attrs={"rows": 4}))


class ReviewCommentReportForm(forms.Form):
    status = forms.ChoiceField(choices=[
        (status, status.label) for status in (CommentReport.Status.PROCESSED, CommentReport.Status.REJECTED)
    ])


class ModerationForm(forms.Form):
    kind = forms.ChoiceField(label=_("Тип инициативы"), choices=Initiative.Kind.choices, required=False)
    action = forms.ChoiceField(
        widget=forms.HiddenInput,
        choices=(("publish", _("Опубликовать")), ("return", _("Вернуть на доработку"))),
    )
    submission_id = forms.IntegerField(required=False, min_value=1, widget=forms.HiddenInput)
    reason = forms.CharField(
        label=_("Причина решения (обязательна при возврате)"), max_length=1000, required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("action") == "return" and not cleaned.get("reason"):
            self.add_error("reason", gettext("Укажите причину возврата."))
        return cleaned
