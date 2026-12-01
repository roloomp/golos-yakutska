from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("", views.index, name="index"),
    path("photos/<int:pk>/", views.photo, name="photo"),
    path("<int:pk>/comment/", views.comment, name="comment"),
    path("<int:pk>/comments/<int:comment_id>/edit/", views.edit_comment, name="edit_comment"),
    path("<int:pk>/comments/<int:comment_id>/delete/", views.delete_comment, name="delete_comment"),
    path("moderation/comments/<int:pk>/", views.review_comment, name="review_comment"),
    path("mine/", views.mine, name="mine"),
    path("favorites/", views.favorites, name="favorites"),
    path("new/suggestion/", views.suggestion, name="suggestion"),
    path("new/", views.create, name="create"),
    path("moderation/", views.queue, name="queue"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/favorite/", views.favorite, name="favorite"),
    path("<int:pk>/edit/", views.edit, name="edit"),
    path("<int:pk>/submit/", views.submit, name="submit"),
    path("<int:pk>/moderate/", views.moderate, name="moderate"),
]
