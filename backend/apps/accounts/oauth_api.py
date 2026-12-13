"""The web half of signing an assistant in: the consent screen's API and the person's connections.

Session sign-in only, like the access key endpoints: an access key (or an assistant's token) can
never approve a connection, list them or end one, so an assistant cannot widen its own access. The
protocol endpoints an assistant itself calls (registration, tokens, discovery) are in
`apps/mcp/oauth_views.py`.

The consent screen is a page of the single-page app (`/oauth/authorize`): the assistant sends the
person's browser there with the OAuth request in the query, the page asks `GET
/oauth/authorization/` what the request is (and whether it is acceptable), shows it, and sends the
answer with `POST`. The `POST` carries the CSRF token like every other write, so a page on another
site cannot approve a connection for a signed-in person by submitting the form itself.
"""

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import RolePermission

from . import oauth
from .authentication import SessionAuthentication401
from .models import OAuthConnection, TokenScope, TokenStatus

REQUEST_FIELDS = (
    "client_id",
    "redirect_uri",
    "response_type",
    "scope",
    "state",
    "code_challenge",
    "code_challenge_method",
    "resource",
)


class AuthorizationRequestSerializer(serializers.Serializer):
    """What an assistant put in the address it sent the person to. Every field is checked by
    `oauth.parse_authorization_request`, which knows the rules; this only carries them."""

    client_id = serializers.CharField(required=False, allow_blank=True, max_length=200)
    redirect_uri = serializers.CharField(required=False, allow_blank=True, max_length=2100)
    response_type = serializers.CharField(required=False, allow_blank=True, max_length=40)
    scope = serializers.CharField(required=False, allow_blank=True, max_length=2100)
    state = serializers.CharField(required=False, allow_blank=True, max_length=2100)
    code_challenge = serializers.CharField(required=False, allow_blank=True, max_length=200)
    code_challenge_method = serializers.CharField(required=False, allow_blank=True, max_length=20)
    resource = serializers.CharField(required=False, allow_blank=True, max_length=2100)


class AuthorizationDecisionSerializer(AuthorizationRequestSerializer):
    decision = serializers.ChoiceField(choices=["allow", "deny"])
    scope_choice = serializers.ChoiceField(
        choices=TokenScope.choices,
        required=False,
        help_text="What the person lets the assistant do. Required when allowing.",
    )


class AuthorizationClientSerializer(serializers.Serializer):
    name = serializers.CharField()


class AuthorizationDetailsSerializer(serializers.Serializer):
    client = AuthorizationClientSerializer()
    redirect_label = serializers.CharField(help_text="Where the person is sent back to, as a host.")
    on_this_computer = serializers.BooleanField(
        help_text="True when the assistant is an app on the person's own computer."
    )
    asked_to_act = serializers.BooleanField(
        help_text="Whether the assistant asked to be able to make changes, not only to look."
    )
    replaces_existing = serializers.BooleanField(
        help_text="This assistant is already connected; approving replaces that connection."
    )
    other_connections = serializers.IntegerField()
    max_connections = serializers.IntegerField()
    lasts_days = serializers.IntegerField(help_text="How long the connection lasts.")


class AuthorizationRedirectSerializer(serializers.Serializer):
    redirect_url = serializers.CharField(help_text="Send the browser here: back to the assistant.")


class AuthorizationProblemSerializer(serializers.Serializer):
    detail = serializers.CharField()
    code = serializers.CharField()
    return_url = serializers.CharField(
        required=False,
        help_text="Where to send the person to tell the assistant, when it can be told.",
    )


def _params(data) -> dict[str, str]:
    return {name: data.get(name, "") for name in REQUEST_FIELDS}


def _problem(exc: oauth.AuthorizationProblem) -> Response:
    body = {"detail": exc.description, "code": exc.error}
    if exc.return_url:
        body["return_url"] = exc.return_url
    return Response(body, status=status.HTTP_400_BAD_REQUEST)


class OAuthAuthorizationView(APIView):
    """`/oauth/authorization/`: look at, and answer, an assistant's request to connect."""

    authentication_classes = [SessionAuthentication401]
    permission_classes = [RolePermission]
    permission_map = {"get": (), "post": ()}

    @extend_schema(
        parameters=[
            OpenApiParameter(name, str, required=False, description="Copied from the request.")
            for name in REQUEST_FIELDS
        ],
        responses={200: AuthorizationDetailsSerializer, 400: AuthorizationProblemSerializer},
        description=(
            "What an assistant is asking for, checked: who it says it is, where the person would "
            "be sent back to, and whether it asked to make changes. A `400` carries the reason, "
            "and `return_url` when the assistant itself can be told."
        ),
    )
    def get(self, request):
        form = AuthorizationRequestSerializer(data=request.query_params)
        form.is_valid(raise_exception=True)
        try:
            asked = oauth.parse_authorization_request(_params(form.validated_data))
        except oauth.AuthorizationProblem as exc:
            return _problem(exc)
        others, replaces = oauth.connection_count(request.user, asked)
        details = {
            "client": {"name": asked.client.name},
            "redirect_label": oauth.redirect_label(asked.redirect_uri),
            "on_this_computer": oauth.is_this_computer(asked.redirect_uri),
            "asked_to_act": oauth.SCOPE_ACT in asked.requested_scopes,
            "replaces_existing": replaces,
            "other_connections": others,
            "max_connections": oauth.MAX_ACTIVE_CONNECTIONS,
            "lasts_days": oauth.CONNECTION_LIFETIME.days,
        }
        return Response(AuthorizationDetailsSerializer(details).data)

    @extend_schema(
        request=AuthorizationDecisionSerializer,
        responses={200: AuthorizationRedirectSerializer, 400: AuthorizationProblemSerializer},
        description=(
            "The person's answer. `allow` needs `scope_choice` (read only, or read and act) and "
            "answers with the address to send the browser to: the assistant's own, with a one-off "
            "code. `deny` answers with the same, carrying `access_denied`."
        ),
    )
    def post(self, request):
        form = AuthorizationDecisionSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        try:
            asked = oauth.parse_authorization_request(_params(data))
        except oauth.AuthorizationProblem as exc:
            return _problem(exc)
        if data["decision"] == "deny":
            return Response({"redirect_url": oauth.deny(asked)})
        if not data.get("scope_choice"):
            raise serializers.ValidationError({"scope_choice": "Choose what the assistant may do."})
        return Response({"redirect_url": oauth.approve(request.user, asked, data["scope_choice"])})


class OAuthConnectionSerializer(serializers.ModelSerializer):
    """One assistant the person has signed in. Never carries a token."""

    name = serializers.CharField(source="client.name", read_only=True)
    status = serializers.ChoiceField(choices=TokenStatus.choices, read_only=True)
    last_used_at = serializers.DateTimeField(read_only=True, allow_null=True)

    class Meta:
        model = OAuthConnection
        fields = [
            "id",
            "name",
            "prefix",
            "scope",
            "status",
            "created_at",
            "expires_at",
            "last_used_at",
        ]
        read_only_fields = fields


class OAuthConnectionViewSet(
    mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet
):
    """`/me/connections/`: the assistants the signed-in person has signed in, and ending them.

    Session sign-in only, for the same reason as the keys: an assistant must not be able to see or
    end its own (or anyone's) connection. Another person's is not in the queryset, so it is a
    404."""

    authentication_classes = [SessionAuthentication401]
    permission_classes = [RolePermission]
    permission_map = {"list": (), "destroy": ()}
    serializer_class = OAuthConnectionSerializer
    pagination_class = None
    filter_backends: list = []
    queryset = OAuthConnection.objects.all()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # schema generation has no signed-in user
            return OAuthConnection.objects.none()
        return OAuthConnection.objects.filter(user=self.request.user)

    @extend_schema(
        description=(
            "The assistants the signed-in person has connected and that still work, newest first."
        )
    )
    def list(self, request, *args, **kwargs):
        connections = oauth.listed_connections(request.user)
        return Response(self.get_serializer(connections, many=True).data)

    @extend_schema(
        request=None,
        responses={204: None},
        description=(
            "Disconnect an assistant at once. Doing it to one that is already gone is fine."
        ),
    )
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance):
        oauth.disconnect(instance, self.request.user)
