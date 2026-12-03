from io import BytesIO

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from PIL import Image

from apps.testing import CityCase

from .models import Comment, Initiative, Photo
from .photos import MAX_PHOTO_BYTES, MAX_PHOTOS

Status = Initiative.Status


class PhotoTests(CityCase):
    def test_duplicate_warning_preserves_new_initiative_and_photo(self):
        Initiative.objects.create(
            author=self.moderator, title=self.fields["title"], description=self.fields["description"],
            status=Status.PUBLISHED,
        )
        response = self.client.post(reverse("catalog:create"), {**self.fields, "photos": self.upload()})
        idea = Initiative.objects.get(author=self.author)
        preview = reverse("catalog:submission_preview", args=[idea.pk])
        self.assertRedirects(response, preview)
        warning = self.client.get(preview)
        self.assertContains(warning, "Похожие инициативы")
        self.assertEqual(Initiative.objects.filter(author=self.author).count(), 1)
        self.assertEqual(idea.status, Status.DRAFT)
        self.assertEqual(idea.photos.count(), 1)
        self.assertFalse(idea.status_events.exists())
        confirmation = warning.context["warning"].confirmation
        self.assertRedirects(
            self.client.post(reverse("catalog:submit", args=[idea.pk]), {"confirmation": confirmation}),
            reverse("catalog:detail", args=[idea.pk]),
        )
        idea.refresh_from_db()
        self.assertEqual(idea.status, Status.IN_MODERATION)
        self.assertEqual(idea.photos.count(), 1)

    def test_submit_with_photos_then_moderate_and_discuss(self):
        self.client.post(reverse("catalog:create"), {**self.fields, "photos": [self.upload(), self.upload()]})
        idea = Initiative.objects.get()
        self.assertEqual(idea.status, Initiative.Status.IN_MODERATION)
        photo = reverse("catalog:photo", args=[idea.photos.first().pk])
        target = reverse("catalog:detail", args=[idea.pk])
        anonymous = Client()
        self.assertNotContains(anonymous.get(reverse("catalog:index")), idea.title)
        self.assertEqual(anonymous.get(photo).status_code, 404)
        self.assertEqual(anonymous.get(target).status_code, 404)
        self.assertContains(self.client.get(target), f'<img src="{photo}"')
        author_response = self.client.get(photo)
        self.assertEqual(author_response.headers["Content-Type"], "image/jpeg")
        self.assertEqual(author_response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(author_response.headers["Cross-Origin-Resource-Policy"], "same-origin")
        self.assertIn("no-store", author_response.headers["Cache-Control"])
        self.client.force_login(self.moderator)
        self.assertEqual(self.client.get(photo).status_code, 200)
        self.assertContains(self.client.get(target), f'<img src="{photo}"')
        self.assertEqual(self.moderate(idea, "publish").status_code, 302)
        self.assertEqual(anonymous.get(photo).status_code, 200)
        self.assertContains(anonymous.get(target), f'<img src="{photo}"')
        unapproved = Photo.objects.create(initiative=idea, image=bytes(idea.photos.first().image))
        unapproved_url = reverse("catalog:photo", args=[unapproved.pk])
        self.assertNotContains(anonymous.get(target), unapproved_url)
        self.assertEqual(anonymous.get(unapproved_url).status_code, 404)
        self.assertContains(anonymous.get(reverse("catalog:index"), {"q": "ЛЕРМОНТОВА"}), idea.title)
        self.client.force_login(self.author)
        text = "Соседям пригодится освещение."
        self.client.post(reverse("catalog:comment", args=[idea.pk]), {"text": text})
        self.assertContains(self.client.get(target), text)
        self.assertNotContains(anonymous.get(target), text)
        accept = reverse("catalog:review_comment", args=[Comment.objects.get().pk])
        self.assertEqual(self.client.post(accept, {"action": "publish"}).status_code, 403)
        self.client.force_login(self.moderator)
        self.assertContains(self.client.get(reverse("catalog:queue")), text)
        self.client.post(accept, {"action": "publish"})
        self.assertContains(anonymous.get(target), text)
        self.assertNotContains(anonymous.get(target), self.author.phone)

    def test_jpeg_is_resized_oriented_and_saved_without_metadata(self):
        exif = Image.Exif()
        exif[274] = 6  # Rotate 90 degrees clockwise.
        exif[270] = "Тестовое описание"
        upload = self.upload("JPEG", size=(2000, 1000), exif=exif, comment=b"private comment")
        source = upload.read()
        upload.seek(0)
        response = self.client.post(reverse("catalog:create"), {**self.fields, "photos": upload})
        self.assertEqual(response.status_code, 302)
        photo = Photo.objects.get()
        stored = bytes(photo.image)
        self.assertNotEqual(stored, source)
        self.assertEqual(self.client.get(reverse("catalog:photo", args=[photo.pk])).content, stored)
        with Image.open(BytesIO(stored)) as image:
            image.load()
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (800, 1600))
            self.assertFalse(image.getexif())
            self.assertNotIn("comment", image.info)

    def test_invalid_images_do_not_leave_partial_initiatives(self):
        url = reverse("catalog:create")
        png = bytearray(self.upload().read())
        idat = png.index(b"IDAT")
        idat_length = int.from_bytes(png[idat - 4:idat], "big")
        png[idat + 4 + idat_length] ^= 1  # Damage the checksum, leaving the pixels intact.
        invalid_images = {
            "unreadable": b"unreadable",
            "unsupported": self.upload("GIF").read(),
            "truncated_jpeg": self.upload("JPEG").read()[:-2],
            "bad_png_checksum": bytes(png),
        }
        for kind, content in invalid_images.items():
            with self.subTest(kind=kind):
                bad = SimpleUploadedFile("wrong.jpg", content, content_type="image/jpeg")
                response = self.client.post(url, {**self.fields, "photos": [self.upload(), bad]})
                self.assertTrue(response.context["form"].has_error("photos", "invalid_photo"))
                self.assertFalse(Initiative.objects.exists())
                self.assertFalse(Photo.objects.exists())

    def test_photo_byte_limit_is_inclusive(self):
        url = reverse("catalog:create")
        png = self.upload().read()
        padded = png.ljust(MAX_PHOTO_BYTES, b"\0")
        for content in (padded + b"\0", padded):
            with self.subTest(size=len(content)):
                upload = SimpleUploadedFile("limit.png", content, content_type="image/png")
                response = self.client.post(url, {**self.fields, "photos": upload})
                if len(content) > MAX_PHOTO_BYTES:
                    self.assertTrue(response.context["form"].has_error("photos", "photo_too_large"))
                    self.assertFalse(Photo.objects.exists())
                else:
                    self.assertEqual(response.status_code, 302)
                    self.assertLess(len(Photo.objects.get().image), MAX_PHOTO_BYTES)

    def test_photo_dimensions_and_animation(self):
        uploads = (
            self.upload(size=(4001, 4000)),
            self.upload(save_all=True, append_images=[Image.new("RGB", (48, 36), "red")]),
        )
        for upload in uploads:
            response = self.client.post(reverse("catalog:create"), {**self.fields, "photos": upload})
            self.assertTrue(response.context["form"].has_error("photos", "photo_dimensions"))
            self.assertFalse(Photo.objects.exists())

    def test_request_body_limit_applies_before_multipart_parsing(self):
        form_budget = settings.DATA_UPLOAD_MAX_MEMORY_SIZE
        photo_budget = MAX_PHOTOS * MAX_PHOTO_BYTES
        cases = (
            (reverse("catalog:create"), form_budget + photo_budget + 1),
            (reverse("catalog:edit", args=[1]), form_budget + photo_budget + 1),
            ("/initiatives/invalid/edit/", form_budget + 1),
        )
        for url, length in cases:
            with self.subTest(url=url):
                response = self.client.generic(
                    "POST", url, content_type="multipart/form-data", CONTENT_LENGTH=str(length),
                )
                self.assertEqual(response.status_code, 413)

    def test_replacing_returned_photos(self):
        self.client.post(reverse("catalog:create"), {**self.fields, "photos": self.upload()})
        idea = Initiative.objects.get()
        old_photo = idea.photos.get().pk
        self.client.force_login(self.moderator)
        self.assertEqual(self.moderate(idea, "return", "Замените фото.").status_code, 302)
        self.client.force_login(self.author)
        edit_url = reverse("catalog:edit", args=[idea.pk])
        broken = SimpleUploadedFile("broken.png", b"broken", content_type="image/png")
        response = self.client.post(edit_url, {
            **self.fields, "title": "Изменённый заголовок", "remove_photos": [old_photo], "photos": broken,
        })
        self.assertTrue(response.context["form"].has_error("photos", "invalid_photo"))
        idea.refresh_from_db()
        self.assertEqual(idea.title, self.fields["title"])
        self.assertEqual(idea.photos.get().pk, old_photo)
        response = self.client.post(edit_url,
                                    {**self.fields, "remove_photos": [old_photo], "photos": self.upload()})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Photo.objects.filter(pk=old_photo).exists())
        self.assertFalse(idea.photos.get().approved)
