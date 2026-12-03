from io import BytesIO
from struct import error as StructError
from zlib import error as ZlibError

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext
from PIL import Image, ImageOps

MAX_PHOTOS = 4
MAX_PHOTO_BYTES = 4 * 1024**2
PHOTO_FORMATS = ("JPEG", "PNG")


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class PhotoField(forms.FileField):
    widget = MultipleFileInput(attrs={"accept": "image/jpeg,image/png"})

    def clean(self, uploads, initial=None):
        if not uploads:
            return []
        if len(uploads) > MAX_PHOTOS:
            raise ValidationError(gettext("Можно добавить до четырёх фотографий."))
        validate_file = super().clean
        return [self.prepare(validate_file(upload)) for upload in uploads]

    @staticmethod
    def prepare(upload):
        if upload.size > MAX_PHOTO_BYTES:
            raise ValidationError(gettext("Каждый файл должен быть не больше 4 МиБ."), code="photo_too_large")
        try:
            with Image.open(upload, formats=PHOTO_FORMATS) as source:
                if source.width * source.height > 16_000_000 or getattr(source, "is_animated", False):
                    raise ValidationError(gettext("Выберите обычное фото до 16 мегапикселей."), code="photo_dimensions")
                # PNG checksums can be invalid even if the pixels can be decoded.
                source.verify()
            with Image.open(upload, formats=PHOTO_FORMATS) as source:
                source.load()
                picture = ImageOps.exif_transpose(source).convert("RGB")
                picture.thumbnail((1600, 1600))
                # JPEG encoding can retain comments from the source image.
                picture.info.clear()
        except Image.DecompressionBombError:
            raise ValidationError(
                gettext("Выберите обычное фото до 16 мегапикселей."), code="photo_dimensions",
            ) from None
        except (OSError, ValueError, SyntaxError, EOFError, IndexError, TypeError, StructError, ZlibError):
            raise ValidationError(
                gettext("Не удалось прочитать фото. Выберите файл JPEG или PNG."), code="invalid_photo",
            ) from None
        with BytesIO() as output:
            picture.save(output, "JPEG", quality=82)
            return output.getvalue()
