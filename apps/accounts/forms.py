from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.ai.moderation import PublicTextFormMixin

from .models import User
from .phone import PHONE_EXAMPLE, normalize_phone


class ProfileForm(PublicTextFormMixin, forms.ModelForm):
    public_fields = ("display_name",)

    class Meta:
        model = User
        fields = ("display_name", "territory")
        labels = {"display_name": _("Имя для комментариев")}

    def __init__(self, *args, allow_name, **kwargs):
        super().__init__(*args, **kwargs)
        if not allow_name:
            del self.fields["display_name"]

    def clean_display_name(self):
        if self.add_prefix("display_name") not in self.data:
            return self.instance.display_name
        return self.cleaned_data["display_name"]


class CurrentPasswordForm(forms.Form):
    password = forms.CharField(
        label=_("Текущий пароль"), strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


def unique_email(value, *, exclude_pk=None):
    """Почта без пробелов. Один адрес (без учёта регистра) может быть привязан только к одному аккаунту."""
    email = (value or "").strip()
    if email:
        taken = User.objects.filter(email__iexact=email)
        if exclude_pk is not None:
            taken = taken.exclude(pk=exclude_pk)
        if taken.exists():
            raise ValidationError(gettext("Эта почта уже привязана к другому аккаунту."), code="unique")
    return email


class RecoveryEmailForm(forms.Form):
    email = forms.EmailField(
        label=_("Почта для восстановления"), required=False, max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    password = forms.CharField(
        label=_("Текущий пароль"), strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_email(self):
        return unique_email(self.cleaned_data["email"], exclude_pk=self.user.pk)


class RecoveryCredentialsForm(forms.Form):
    phone = forms.CharField(
        label=_("Номер телефона"), max_length=32,
        widget=forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel", "placeholder": PHONE_EXAMPLE}),
    )
    recovery_code = forms.RegexField(
        r"\A[A-Za-z0-9_-]{43}\Z", label=_("Резервный код"), max_length=43,
        widget=forms.PasswordInput(attrs={"autocomplete": "off"}),
        error_messages={"invalid": _("Введите резервный код целиком.")},
    )

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])


class PhoneLoginMixin:
    """Вход по телефону: номер приводится к одному виду до проверки пароля."""

    error_messages = {
        "invalid_login": _("Неверный номер телефона или пароль."),
        "inactive": _("Эта учётная запись отключена."),
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["username"]
        # Номер можно вводить с пробелами и скобками, поэтому лимит длиннее 12 символов.
        field.max_length = 32
        field.widget.attrs.update(
            {
                "maxlength": 32,
                "autocomplete": "tel",
                "inputmode": "tel",
                "placeholder": PHONE_EXAMPLE,
            }
        )

    def clean_username(self):
        raw = self.cleaned_data["username"]
        try:
            return normalize_phone(raw)
        except ValidationError:
            # Неверный формат не раскрываем отдельно: пользователь увидит общую ошибку входа.
            return raw


class PhoneAuthenticationForm(PhoneLoginMixin, AuthenticationForm):
    pass


class RegistrationForm(PublicTextFormMixin, forms.ModelForm):
    public_fields = ("display_name",)

    phone = forms.CharField(
        label=_("Номер телефона"),
        max_length=32,
        widget=forms.TextInput(
            attrs={"autocomplete": "tel", "inputmode": "tel", "placeholder": PHONE_EXAMPLE}
        ),
    )
    password1 = forms.CharField(
        label=_("Пароль"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text=_("Не короче 8 символов, не только цифры, не из списка частых паролей."),
    )
    password2 = forms.CharField(
        label=_("Повторите пароль"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    personal_data_consent = forms.BooleanField(
        label=_("Я даю согласие на обработку персональных данных"),
        error_messages={"required": _("Для регистрации необходимо согласие на обработку персональных данных.")},
    )

    class Meta:
        model = User
        fields = ("phone", "display_name", "email")
        labels = {
            "display_name": _("Имя для комментариев (необязательно)"),
            "email": _("Почта для восстановления пароля (необязательно)"),
        }
        help_texts = {
            "display_name": _("Если оставить пустым, будет «Житель №…»."),
            "email": _("На неё придёт ссылка для сброса пароля. Почта не видна другим жителям."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["phone"].help_text = gettext("Российский мобильный номер, например %(PHONE_EXAMPLE)s.") % {
            "PHONE_EXAMPLE": PHONE_EXAMPLE,
        }

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        if User.objects.filter(phone=phone).exists():
            raise ValidationError(gettext("Этот номер уже зарегистрирован."), code="unique")
        return phone

    def clean_email(self):
        return unique_email(self.cleaned_data["email"])

    def clean_password2(self):
        password1 = self.cleaned_data.get("password1")
        password2 = self.cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            raise ValidationError(gettext("Пароли не совпадают."), code="password_mismatch")
        return password2

    def _post_clean(self):
        super()._post_clean()
        password = self.cleaned_data.get("password2")
        if password:
            try:
                password_validation.validate_password(password, self.instance)
            except ValidationError as error:
                self.add_error("password2", error)

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user
