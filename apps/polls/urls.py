from django.urls import path

from . import contest_views, views

app_name = "polls"

urlpatterns = [
    path("", views.index, name="index"),
    path("contests/", contest_views.index, name="contests"),
    path("contests/new/", contest_views.create, name="contest_create"),
    path("contests/<int:pk>/", contest_views.detail, name="contest"),
    path("contests/<int:pk>/apply/<int:initiative_id>/", contest_views.apply, name="contest_apply"),
    path("contests/<int:pk>/admit/<int:entry_id>/", contest_views.admit, name="contest_admit"),
    path("winners/", contest_views.winners, name="winners"),
    path("winners/<int:pk>/status/", contest_views.update_winner, name="winner_status"),
    path("organize/", views.organize, name="organize"),
    path("organize/<int:pk>/", views.manage, name="manage"),
    path("organize/<int:pk>/transition/", views.transition, name="transition"),
    path("<int:pk>/", views.detail, name="detail"),
    path("<int:pk>/status/", views.status, name="status"),
    path("<int:pk>/results/", views.results, name="results"),
    path("<int:pk>/vote/", views.vote, name="vote"),
]
