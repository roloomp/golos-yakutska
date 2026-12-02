from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from .models import User
from .phone import PHONE_EXAMPLE, normalize_phone


class ProfileForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ("display_name", "territory")
        labels = {"display_name": "Имя для комментариев"}
        help_texts = {"display_name": "Это имя увидят другие жители."}

    def __init__(self, *args, allow_name, **kwargs):
        super().__init__(*args, **kwargs)
        if not allow_name:
            del self.fields["display_name"]

    def clean_display_name(self):
        if self.add_prefix("display_name") not in self.data:
            return self.instance.display_name
        return self.cleaned_data["display_name"]


class RecoveryCodeForm(forms.Form):
    password = forms.CharField(
        label="Текущий пароль", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )


class RecoveryCredentialsForm(forms.Form):
    phone = forms.CharField(
        label="Номер телефона", max_length=32,
        widget=forms.TextInput(attrs={"autocomplete": "tel", "inputmode": "tel", "placeholder": PHONE_EXAMPLE}),
    )
    recovery_code = forms.RegexField(
        r"\A[A-Za-z0-9_-]{43}\Z", label="Резервный код", max_length=43,
        widget=forms.PasswordInput(attrs={"autocomplete": "off"}),
        error_messages={"invalid": "Введите резервный код целиком."},
    )

    def clean_phone(self):
        return normalize_phone(self.cleaned_data["phone"])


class PhoneLoginMixin:
    """Вход по телефону: номер приводится к одному виду до проверки пароля."""

    error_messages = {
        "invalid_login": "Неверный номер телефона или пароль.",
        "inactive": "Эта учётная запись отключена.",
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


class RegistrationForm(forms.ModelForm):
    phone = forms.CharField(
        label="Номер телефона",
        max_length=32,
        help_text=f"Российский мобильный номер, например {PHONE_EXAMPLE}. Другим людям он не показывается.",
        widget=forms.TextInput(
            attrs={"autocomplete": "tel", "inputmode": "tel", "placeholder": PHONE_EXAMPLE}
        ),
    )
    password1 = forms.CharField(
        label="Пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Не короче 8 символов, не только цифры, не из списка частых паролей.",
    )
    password2 = forms.CharField(
        label="Повторите пароль",
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = User
        fields = ("phone", "display_name")
        labels = {"display_name": "Имя для комментариев (необязательно)"}
        help_texts = {
            "display_name": "Это имя увидят другие жители. Если оставить пустым, будет «Житель №…»."
        }

    def clean_phone(self):
        phone = normalize_phone(self.cleaned_data["phone"])
        if User.objects.filter(phone=phone).exists():
            raise ValidationError("Этот номер уже зарегистрирован.", code="unique")
        return phone

    def clean_password2(self):
        password1 = self.cleaned_data.get("password1")
        password2 = self.cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            raise ValidationError("Пароли не совпадают.", code="password_mismatch")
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
