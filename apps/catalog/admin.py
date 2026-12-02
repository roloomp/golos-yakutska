from django import forms
from django.contrib import admin

from .models import Category, Territory


class TerritoryAdminForm(forms.ModelForm):
    class Meta:
        model = Territory
        fields = ("name", "key")
        labels = {"key": "Код территории"}
        help_texts = {"key": "Латинские буквы, цифры, дефисы и подчёркивания. Код сохраняется после создания."}

    def clean_key(self):
        key = self.cleaned_data["key"]
        if key.casefold() == "citywide":
            raise forms.ValidationError("Этот код зарезервирован для общегородского фильтра.", code="reserved")
        return key


@admin.register(Territory)
class TerritoryAdmin(admin.ModelAdmin):
    form = TerritoryAdminForm
    list_display = ("name", "key")
    search_fields = ("name", "key")

    def get_readonly_fields(self, request, obj=None):
        return ("key",) if obj else ()

    def get_deleted_objects(self, objs, request):
        deleted, counts, permissions, protected = super().get_deleted_objects(objs, request)
        if protected:
            protected = ["Инициативы, которым назначена одна из выбранных территорий."]
        return deleted, counts, permissions, protected


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "slug")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}

    def get_readonly_fields(self, request, obj=None):
        return ("slug",) if obj else ()

    def get_prepopulated_fields(self, request, obj=None):
        return {} if obj else super().get_prepopulated_fields(request, obj)
