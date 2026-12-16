from django.urls import path

from system.auth_views import (
    CaptchaView,
    ChangePasswordView,
    LoginView,
    LogoutView,
    ProfileView,
    RefreshView,
)

urlpatterns = [
    path("captcha/", CaptchaView.as_view(), name="captcha"),
    path("login/", LoginView.as_view(), name="login"),
    path("refresh/", RefreshView.as_view(), name="token-refresh"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("profile/", ProfileView.as_view(), name="profile"),
    path("password/", ChangePasswordView.as_view(), name="change-password"),
]
