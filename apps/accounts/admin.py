from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.forms import UserChangeForm

from .forms import PhoneLoginMixin, RegistrationForm
from .models import User


class AdminPhoneLoginForm(PhoneLoginMixin, AdminAuthenticationForm):
    """Вход в админку по телефону в любом удобном написании."""


admin.site.login_form = AdminPhoneLoginForm


class UserAdminChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"


class UserAdminCreationForm(RegistrationForm):
    class Meta(RegistrationForm.Meta):
        fields = ("phone", "display_name", "role")


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = UserAdminChangeForm
    add_form = UserAdminCreationForm
    ordering = ("-date_joined",)
    list_display = ("phone", "display_name", "role", "gosuslugi_linked_at", "is_staff", "is_active")
    list_filter = ("role", "is_staff", "is_active")
    search_fields = ("phone", "display_name")
    filter_horizontal = ("groups", "user_permissions")
    fieldsets = (
        (None, {"fields": ("phone", "password")}),
        ("Восстановление пароля", {
            "fields": ("email",),
            "description": "Укажите адрес только после проверки, что он принадлежит владельцу аккаунта.",
        }),
        ("Профиль", {"fields": ("display_name", "role", "gosuslugi_linked_at")}),
        (
            "Права",
            {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")},
        ),
        ("Даты", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("phone", "display_name", "role", "password1", "password2"),
            },
        ),
    )
