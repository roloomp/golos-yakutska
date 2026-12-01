from django.urls import path

from . import views

app_name = "surveys"
urlpatterns = [
    path("new/<int:initiative_id>/", views.create, name="create"),
    path("<int:pk>/", views.detail, name="detail"),
]
