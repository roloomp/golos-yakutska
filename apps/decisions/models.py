from django.conf import settings
from django.db import models


class Review(models.Model):
    initiative = models.ForeignKey("catalog.Initiative", on_delete=models.PROTECT)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    is_demo = models.BooleanField(default=True)
