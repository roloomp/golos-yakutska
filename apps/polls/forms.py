from django import forms
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.ai.moderation import PublicTextFormMixin
from apps.catalog.models import Initiative
from config.form_fields import SafeDateTimeField, SingleChoiceRadio

from .models import ContestCycle


class VoteForm(forms.Form):
    option = forms.TypedChoiceField(
        label=_("Выберите один вариант"),
        coerce=int,
        widget=SingleChoiceRadio,
        error_messages={"required": _("Выберите один вариант."), "invalid_choice": _("Недействительный вариант.")},
    )

    def __init__(self, *args, options, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["option"].choices = [
            (option.pk, option.label) for option in options
        ]


class RulesForm(PublicTextFormMixin, forms.Form):
    public_fields = ("organizer_name", "question", "purpose", "results_use")

    organizer_name = forms.CharField(label=_("Организатор"), max_length=120)
    question = forms.CharField(label=_("Вопрос"), max_length=250)
    purpose = forms.CharField(label=_("Зачем проводится"), max_length=2000, widget=forms.Textarea)
    results_use = forms.CharField(label=_("Как используют итоги"), max_length=2000, widget=forms.Textarea)
    starts_at = SafeDateTimeField(
        label=_("Начало (время Якутска)"),
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    ends_at = SafeDateTimeField(
        label=_("Окончание (время Якутска)"),
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )

    def clean(self):
        cleaned = super().clean()
        start = cleaned.get("starts_at")
        end = cleaned.get("ends_at")
        if start and start <= timezone.now():
            self.add_error("starts_at", gettext("Укажите время начала в будущем."))
        if start and end and start >= end:
            self.add_error("ends_at", gettext("Окончание должно быть позже начала."))
        return cleaned


class DraftForm(RulesForm):
    field_order = ["initiative", "organizer_name", "question", "purpose", "results_use",
                   "starts_at", "ends_at", "demo_review"]
    initiative = forms.ModelChoiceField(
        label=_("Инициатива"),
        queryset=Initiative.objects.filter(status=Initiative.Status.PUBLISHED, kind="").order_by("title", "pk"),
    )
    demo_review = forms.BooleanField(label=_("Подтверждаю, что тестовая проверка инициативы проведена"))


def _contest_time(label):
    return SafeDateTimeField(
        label=label, widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )


class ContestForm(PublicTextFormMixin, forms.Form):
    public_fields = ("name", "purpose")

    name = forms.CharField(label=_("Название конкурса"), max_length=250)
    purpose = forms.CharField(label=_("О конкурсе"), max_length=2000, widget=forms.Textarea)
    finalist_limit = forms.IntegerField(label=_("Количество финалистов"), min_value=1, max_value=32767, initial=5)
    tie_break = forms.ChoiceField(
        label=_("Правило при равенстве голосов"), choices=[("", _("Выберите правило")), *ContestCycle.TieBreak.choices],
    )
    starts_at = _contest_time(_("Начало отбора и окончание приёма заявок (время Якутска)"))
    cutoff = _contest_time(_("Окончание отбора"))
    final_starts_at = _contest_time(_("Начало финала"))
    ends_at = _contest_time(_("Окончание финала"))
