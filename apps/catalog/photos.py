from io import BytesIO

from django import forms
from django.core.exceptions import ValidationError


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class PhotoField(forms.FileField):
    widget = MultipleFileInput(attrs={"accept": "image/jpeg,image/png"})

    def clean(self, uploads, initial=None):
        if not uploads:
            return []
        if len(uploads) > 4:
            raise ValidationError("Можно добавить до четырёх фотографий.")
        validate_file = super().clean
        return [self.prepare(validate_file(upload)) for upload in uploads]

    @staticmethod
    def prepare(upload):
        from PIL import Image, ImageOps

        if upload.size > 4 * 1024**2:
            raise ValidationError("Каждый файл должен быть не больше 4 МБ.")
        try:
            with Image.open(upload, formats=("JPEG", "PNG")) as source:
                if source.width * source.height > 16_000_000 or source.is_animated:
                    raise ValidationError("Выберите обычное фото до 16 мегапикселей.")
                source.load()
                picture = ImageOps.exif_transpose(source).convert("RGB")
                picture.thumbnail((1600, 1600))
                output = BytesIO()
                picture.save(output, "JPEG", quality=82)
                return output.getvalue()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise ValidationError("Не удалось прочитать фото. Выберите файл JPEG или PNG.") from None
