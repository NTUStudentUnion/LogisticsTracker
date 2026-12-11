from django.urls import path

from . import auth_views as v

urlpatterns = [
    path("config", v.AuthConfigView.as_view(), name="auth-config"),
    path("me", v.MeView.as_view(), name="auth-me"),
    path("logout", v.LogoutView.as_view(), name="auth-logout"),
    path("microsoft/login", v.microsoft_login, name="auth-microsoft-login"),
    path("microsoft/callback", v.microsoft_callback, name="auth-microsoft-callback"),
    path("dev/users", v.DevUsersView.as_view(), name="auth-dev-users"),
    path("dev/login", v.DevLoginView.as_view(), name="auth-dev-login"),
]
