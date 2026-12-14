"""Session and sign-in endpoints, mounted at /api/auth/.

Flow: the SPA sends the browser to /api/auth/microsoft/login -> Microsoft ->
/api/auth/microsoft/callback -> redirect back into the SPA with a Django session cookie set.
The browser never holds a token.
Every failure redirects to /login?error=<code> so the SPA can show a friendly message.
"""

from urllib.parse import quote, urlsplit

from django.conf import settings
from django.contrib.auth import login, logout
from django.http import Http404, HttpResponseRedirect
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps import audit

from . import microsoft
from .models import User
from .serializers import MeSerializer
from .services import resolve_microsoft_sign_in

FLOW_SESSION_KEY = "ms_auth_flow"
NEXT_SESSION_KEY = "ms_auth_next"


def safe_next(value: str | None) -> str:
    """Only same-site absolute paths; anything else (open-redirect attempts) becomes '/'."""
    if not value or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    parts = urlsplit(value)
    return value if not parts.scheme and not parts.netloc else "/"


def _spa(path: str) -> HttpResponseRedirect:
    return HttpResponseRedirect(f"{settings.PUBLIC_BASE_URL}{path}")


def _login_error(code: str) -> HttpResponseRedirect:
    return _spa(f"/login?error={quote(code)}")


class AuthConfigSerializer(serializers.Serializer):
    microsoft_enabled = serializers.BooleanField()
    dev_login_enabled = serializers.BooleanField()


@method_decorator(ensure_csrf_cookie, name="dispatch")
class AuthConfigView(APIView):
    """What sign-in options exist. Also primes the CSRF cookie for the SPA."""

    permission_classes = [AllowAny]
    authentication_classes: list = []

    @extend_schema(responses=AuthConfigSerializer, auth=[])
    def get(self, request):
        return Response(
            {
                "microsoft_enabled": microsoft.is_configured(),
                "dev_login_enabled": settings.DEV_LOGIN_ENABLED,
            }
        )


@method_decorator(ensure_csrf_cookie, name="dispatch")
class MeView(APIView):
    """The current user. 401 when signed out."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=MeSerializer)
    def get(self, request):
        return Response(MeSerializer(request.user).data)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        audit.record(
            request.user, "auth.sign_out", request.user, f"{request.user.email} signed out"
        )
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


@require_GET
def microsoft_login(request):
    if not microsoft.is_configured():
        return _login_error("microsoft_not_configured")
    flow = microsoft.start_flow()
    request.session[FLOW_SESSION_KEY] = flow
    request.session[NEXT_SESSION_KEY] = safe_next(request.GET.get("next"))
    return HttpResponseRedirect(flow["auth_uri"])


@require_GET
def microsoft_callback(request):
    flow = request.session.pop(FLOW_SESSION_KEY, None)
    next_path = request.session.pop(NEXT_SESSION_KEY, "/")
    if not flow:
        return _login_error("session_expired")
    if request.GET.get("error"):
        return _login_error("microsoft_denied")
    try:
        result = microsoft.finish_flow(flow, request.GET.dict())
    except ValueError:  # state mismatch (e.g. a replayed or forged callback)
        return _login_error("invalid_state")
    claims = result.get("id_token_claims")
    if not claims or "error" in result:
        return _login_error("microsoft_failed")
    # The tenant is checked first thing inside the service (error "wrong_tenant"), before any claim
    # is used to look a person up.
    outcome = resolve_microsoft_sign_in(claims)
    if outcome.error:
        return _login_error(outcome.error.value)
    login(request, outcome.user)
    return _spa(next_path)


# --- Development shortcut -------------------------------------------------------------------
def _require_dev_login():
    if not settings.DEV_LOGIN_ENABLED:
        raise Http404


class DevUserSerializer(serializers.ModelSerializer):
    role = serializers.CharField(source="role.name")

    class Meta:
        model = User
        fields = ["id", "email", "display_name", "role"]


@extend_schema(exclude=True)  # development aid, deliberately not part of the public contract
class DevUsersView(APIView):
    """Lists active users so a developer can pick one. 404 unless DEV_LOGIN_ENABLED (and DEBUG)."""

    permission_classes = [AllowAny]
    authentication_classes: list = []

    def get(self, request):
        _require_dev_login()
        users = User.objects.filter(is_active=True).select_related("role")
        return Response(DevUserSerializer(users, many=True).data)


@extend_schema(exclude=True)
class DevLoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes: list = []

    def post(self, request):
        _require_dev_login()
        user = (
            User.objects.filter(is_active=True, email__iexact=str(request.data.get("email", "")))
            .select_related("role")
            .first()
        )
        if user is None:
            return Response({"detail": "No such active user."}, status=status.HTTP_404_NOT_FOUND)
        login(request, user)
        return Response(MeSerializer(user).data)
