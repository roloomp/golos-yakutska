from django.contrib.auth.views import LogoutView
from django.urls import path

from . import password_reset, views

app_name = "accounts"

urlpatterns = [
    path("register/", views.register, name="register"),
    path("login/", views.UserLoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("profile/", views.profile, name="profile"),
    path("profile/<int:pk>/", views.public_profile, name="public_profile"),
    path("profile/data-export/", views.data_export, name="data_export"),
    path("profile/password/", views.password_change, name="password_change"),
    path("profile/recovery-code/", views.recovery_code, name="recovery_code"),
    path("profile/recovery-email/", views.recovery_email, name="recovery_email"),
    path("password/recover/", views.password_recover, name="password_recover"),
    path("password/reset/", password_reset.ResetRequestView.as_view(), name="password_reset"),
    path("password/reset/sent/", password_reset.ResetDoneView.as_view(), name="password_reset_done"),
    path("password/reset/complete/", password_reset.ResetCompleteView.as_view(), name="password_reset_complete"),
    path(
        "password/reset/<uidb64>/<token>/",
        password_reset.ResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path("profile/gosuslugi/", views.link_gosuslugi, name="gosuslugi"),
    path("notifications/", views.notifications, name="notifications"),
    path("notifications/<int:pk>/read/", views.read_notification, name="read_notification"),
]
