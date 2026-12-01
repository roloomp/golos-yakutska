from django.urls import path

from . import views

app_name = "polls"

urlpatterns = [
    path("", views.index, name="index"),
    path("organize/", views.organize, name="organize"),
    path("organize/<int:pk>/", views.manage, name="manage"),
    path("organize/<int:pk>/transition/", views.transition, name="transition"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/status/", views.status, name="status"),
    path("<int:pk>/results/", views.results, name="results"),
    path("<int:pk>/vote/", views.vote, name="vote"),
]
