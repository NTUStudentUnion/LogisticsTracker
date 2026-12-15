"""Administration API: users (invitations), roles and the permission catalogue."""

from django.db.models import Count
from django.utils.cache import add_never_cache_headers
from drf_spectacular.utils import extend_schema
from rest_framework import generics, mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps import audit
from apps.catalog.models import Committee
from apps.core.exceptions import Conflict
from apps.core.limits import MAX_BULK_USERS
from apps.core.permissions import RolePermission
from apps.core.viewsets import AuditedModelViewSet, diff, snapshot
from apps.telegram import linking as telegram_linking
from apps.telegram.linking import handle_state

from .authentication import SessionAuthentication401
from .emails import send_invitation
from .models import AccessToken, Role, User
from .names import name_from_email
from .permissions import PERMISSION_CODES
from .serializers import (
    AccessTokenCreatedSerializer,
    AccessTokenCreateSerializer,
    AccessTokenSerializer,
    MeSerializer,
    PermissionDefSerializer,
    permission_catalogue,
)
from .services import (
    create_token,
    ensure_can_edit_role,
    ensure_can_give_permissions,
    ensure_can_give_role,
    ensure_can_manage_user,
    revoke_token,
)


def _other_active_admins(exclude: User):
    return User.objects.filter(is_active=True, role__grants_all=True).exclude(pk=exclude.pk)


class UserSerializer(serializers.ModelSerializer):
    # Declared here so that the model's own "unique" check does not answer first, with a message
    # that reads "user with this email already exists" and ignores capitals: `validate_email`
    # below does the same job, case-insensitively, in words that fit an invitation.
    email = serializers.EmailField(max_length=User._meta.get_field("email").max_length)
    role_name = serializers.CharField(source="role.name", read_only=True)
    committees = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Committee.objects.all(), required=False
    )
    invitation_pending = serializers.BooleanField(read_only=True)
    telegram_linked = serializers.SerializerMethodField(
        help_text="Whether the person has linked a Telegram account."
    )
    telegram_verified = serializers.SerializerMethodField(
        help_text="Whether the handle equals the username of the Telegram account they linked."
    )
    display_name = serializers.CharField(
        max_length=User._meta.get_field("display_name").max_length,
        required=False,
        allow_blank=True,
        help_text=(
            "Optional. Left blank, a name is guessed from the email and the person chooses"
            " their own the first time they sign in."
        ),
    )

    def get_telegram_linked(self, obj: User) -> bool:
        return hasattr(obj, "telegram_account")

    def get_telegram_verified(self, obj: User) -> bool:
        return handle_state(obj, getattr(obj, "telegram_account", None)) == "verified"

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "display_name",
            "display_name_confirmed",
            "phone",
            "telegram",
            "telegram_linked",
            "telegram_verified",
            "profile_completed",
            "role",
            "role_name",
            "committees",
            "is_active",
            "invitation_pending",
            "last_login",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "display_name_confirmed",
            "profile_completed",
            "last_login",
            "created_at",
        ]

    def validate_email(self, value: str) -> str:
        value = value.strip().lower()
        if self.instance is not None:
            if value == self.instance.email:
                return value
            if not self.instance.invitation_pending:
                raise serializers.ValidationError(
                    "The email of a user who has already signed in cannot be changed."
                )
        if User.objects.filter(email__iexact=value).exclude(pk=getattr(self.instance, "pk", None)):
            raise serializers.ValidationError("This email has already been registered.")
        return value

    def validate(self, attrs):
        user = self.instance
        actor = self.context["request"].user
        # Who may do this is decided in services.py (what you hold is all you may give out).
        if user is None:
            ensure_can_give_role(actor, attrs["role"])
            return attrs
        ensure_can_manage_user(actor, user)
        new_role = attrs.get("role", user.role)
        ensure_can_give_role(actor, new_role, target=user)
        new_active = attrs.get("is_active", user.is_active)
        if user.pk == actor.pk and not new_active:
            raise serializers.ValidationError({"is_active": "You cannot deactivate yourself."})
        was_admin = user.is_active and user.role.grants_all
        stays_admin = new_active and new_role.grants_all
        if was_admin and not stays_admin and not _other_active_admins(user).exists():
            raise serializers.ValidationError("At least one active administrator is required.")
        return attrs

    def create(self, validated_data):
        committees = validated_data.pop("committees", [])
        email = validated_data.pop("email")
        # Blank is allowed: `create_user` then guesses a name from the email, unconfirmed.
        display_name = validated_data.pop("display_name", "")
        user = User.objects.create_user(
            email,
            display_name,
            invited_by=self.context["request"].user,
            **validated_data,
        )
        user.committees.set(committees)
        return user

    def update(self, instance, validated_data):
        if "display_name" in validated_data:
            name = validated_data["display_name"].strip()
            email = validated_data.get("email", instance.email)
            if not name:
                # Clearing the name hands the choice back: they are asked at their next visit.
                validated_data["display_name"] = name_from_email(email)
                validated_data["display_name_confirmed"] = False
            elif name != instance.display_name:
                validated_data["display_name_confirmed"] = True
        return super().update(instance, validated_data)


class BulkUserCreateSerializer(serializers.Serializer):
    """Several invitations in one request. Every row is checked like a single invitation, and the
    rows are added together or not at all, so a file with one bad row changes nothing and can be
    fixed and sent again without anyone being invited twice."""

    users = UserSerializer(many=True, allow_empty=False, max_length=MAX_BULK_USERS)
    send_invitations = serializers.BooleanField(
        default=True,
        help_text="Email each person to say they have access, as inviting one person does.",
    )

    def validate_users(self, rows: list[dict]) -> list[dict]:
        """The same address twice in one request: each row is checked against the people who
        already exist, so only the request as a whole can see this."""
        first_seen: dict[str, int] = {}
        problems: dict[str, dict] = {}  # keyed by the row's position, as DRF keys the other errors
        for index, row in enumerate(rows):
            email = row["email"]  # already trimmed and lower-cased by `UserSerializer`
            if email in first_seen:
                problems[str(index)] = {
                    "email": [f"This email is also in row {first_seen[email] + 1}."]
                }
            else:
                first_seen[email] = index
        if problems:
            raise serializers.ValidationError(problems)
        return rows

    def create(self, validated_data: dict) -> list[User]:
        rows = UserSerializer(context=self.context)
        return [rows.create(dict(row)) for row in validated_data["users"]]


class BulkUserCreatedSerializer(serializers.Serializer):
    """The people that were added, in the order they were sent."""

    users = UserSerializer(many=True, read_only=True)


class UserViewSet(AuditedModelViewSet):
    queryset = User.objects.select_related("role", "telegram_account").prefetch_related(
        "committees"
    )
    serializer_class = UserSerializer
    audit_entity = "user"
    audit_fields = ("email", "display_name", "phone", "telegram", "role", "committees", "is_active")
    filterset_fields = ["role", "is_active", "committees"]
    search_fields = ["email", "display_name"]
    ordering_fields = ["display_name", "email", "last_login", "created_at"]
    permission_map = dict.fromkeys(
        [
            "list",
            "retrieve",
            "create",
            "update",
            "partial_update",
            "destroy",
            "resend_invite",
            "bulk",
            "unlink_telegram",
        ],
        "users.manage",
    )

    def audit_label(self, obj) -> str:
        return obj.email

    def perform_create(self, serializer):
        super().perform_create(serializer)
        send_invitation(serializer.instance, self.request.user)

    @extend_schema(
        request=BulkUserCreateSerializer,
        responses={201: BulkUserCreatedSerializer},
        description=(
            f"Invite up to {MAX_BULK_USERS} people at once. Each row is what inviting one person "
            "takes (`email` and `role` are required). If any row is refused nothing is added: the "
            "`400` names each refused row by its position in `users`."
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="bulk",
        # A POST that creates: the list's filters and pages do not apply to it.
        filter_backends=[],
        pagination_class=None,
    )
    def bulk(self, request):
        form = BulkUserCreateSerializer(data=request.data, context=self.get_serializer_context())
        form.is_valid(raise_exception=True)
        people = form.save()
        for user in people:
            self.audit_created(user)
            if form.validated_data["send_invitations"]:
                send_invitation(user, request.user)
        body = BulkUserCreatedSerializer(
            {"users": people}, context=self.get_serializer_context()
        ).data
        return Response(body, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post"], url_path="resend-invite")
    def resend_invite(self, request, pk=None):
        user = self.get_object()
        if not user.invitation_pending or not user.is_active:
            raise Conflict("Only pending invitations can be resent.", code="not_pending")
        send_invitation(user, request.user)
        audit.record(request.user, "user.invite_resent", user, f"Resent invitation to {user.email}")
        return Response(status=204)

    @extend_schema(
        request=None,
        responses={204: None},
        description=(
            "End a person's Telegram link, for example when they lost the account. The bot stops "
            "answering that Telegram account and nothing more is sent to it except a note that it "
            "was unlinked."
        ),
    )
    @action(detail=True, methods=["post"], url_path="unlink-telegram")
    def unlink_telegram(self, request, pk=None):
        user = self.get_object()
        ensure_can_manage_user(request.user, user)
        account = telegram_linking.account_for(user)
        if account is None:
            raise Conflict("Telegram is not linked for this person.", code="not_linked")
        telegram_linking.unlink(account, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_destroy(self, instance):
        if instance.pk == self.request.user.pk:
            raise Conflict("You cannot delete yourself.", code="self_delete")
        ensure_can_manage_user(self.request.user, instance)
        if not instance.invitation_pending:
            raise Conflict(
                "This person has signed in before. Deactivate them instead of deleting.",
                code="has_signed_in",
            )
        super().perform_destroy(instance)


class RoleSerializer(serializers.ModelSerializer):
    user_count = serializers.IntegerField(read_only=True, default=0)
    # Stored as JSON; declared here so the OpenAPI schema (and the SPA's types) say list of codes.
    permissions = serializers.ListField(child=serializers.CharField(), required=False)

    class Meta:
        model = Role
        fields = [
            "id",
            "name",
            "description",
            "permissions",
            "grants_all",
            "is_system",
            "user_count",
        ]
        read_only_fields = ["id", "grants_all", "is_system", "user_count"]

    def validate_name(self, value: str) -> str:
        value = value.strip()
        clash = Role.objects.filter(name__iexact=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A role with this name already exists.")
        return value

    def validate_permissions(self, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - PERMISSION_CODES)
        if unknown:
            raise serializers.ValidationError(f"Unknown permission codes: {', '.join(unknown)}")
        return sorted(set(value))

    def validate(self, attrs):
        role = self.instance
        actor = self.context["request"].user
        # What you hold is all you may give out (services.py): not onto a new role, nor this one.
        if role is not None:
            ensure_can_edit_role(actor, role)
        if "permissions" in attrs:
            ensure_can_give_permissions(actor, attrs["permissions"])
        if role is not None:
            if role.is_system and "name" in attrs and attrs["name"] != role.name:
                raise serializers.ValidationError({"name": "Built-in roles cannot be renamed."})
            if role.grants_all and "permissions" in attrs:
                raise serializers.ValidationError(
                    {"permissions": "The administrator role always holds every permission."}
                )
        return attrs


class RoleViewSet(AuditedModelViewSet):
    queryset = Role.objects.annotate(user_count=Count("users")).order_by("name")
    serializer_class = RoleSerializer
    audit_entity = "role"
    audit_fields = ("name", "description", "permissions")
    pagination_class = None
    search_fields = ["name"]
    permission_map = {
        "list": ("users.manage", "roles.manage"),
        "retrieve": ("users.manage", "roles.manage"),
        "create": "roles.manage",
        "update": "roles.manage",
        "partial_update": "roles.manage",
        "destroy": "roles.manage",
    }

    def perform_destroy(self, instance):
        if instance.is_system:
            raise Conflict("Built-in roles cannot be deleted.", code="system_role")
        super().perform_destroy(instance)


class ProfileSerializer(MeSerializer):
    """The signed-in user's own profile: name, phone, Telegram and theme are theirs to change."""

    profile_completed = serializers.BooleanField(
        required=False,
        help_text=(
            "Send true when the person has been through the welcome step (the app shows it at"
            " their first sign-in). It cannot be set back to false."
        ),
    )

    class Meta(MeSerializer.Meta):
        read_only_fields = [
            "id",
            "email",
            "display_name_confirmed",
            "role",
            "committees",
            "permissions",
        ]

    def validate_profile_completed(self, value: bool) -> bool:
        if not value:
            raise serializers.ValidationError("A profile that has been completed stays completed.")
        return value


class ProfileView(generics.RetrieveUpdateAPIView):
    """`/me/`: read your profile, change your name, phone, Telegram handle and colour theme."""

    serializer_class = ProfileSerializer
    permission_classes = [RolePermission]
    permission_map = {"get": (), "put": (), "patch": ()}
    # The theme is a display preference, not a record change: switching it must not fill the audit
    # log, so only the details other people see are audited.
    audit_fields = ("display_name", "phone", "telegram")

    def get_object(self):
        return self.request.user

    def perform_update(self, serializer):
        before = snapshot(serializer.instance, self.audit_fields)
        # Saving a name, even the suggestion unchanged, is the person choosing it: never ask again.
        extra = (
            {"display_name_confirmed": True} if "display_name" in serializer.validated_data else {}
        )
        user = serializer.save(**extra)
        changes = diff(before, snapshot(user, self.audit_fields))
        if changes:
            audit.record(user, "profile.updated", user, "Updated profile", changes)


class PermissionCatalogueView(APIView):
    """Every permission the system knows, grouped for display when editing roles."""

    permission_classes = [RolePermission]
    permission_map = {"get": ("users.manage", "roles.manage")}

    @extend_schema(responses=PermissionDefSerializer(many=True))
    def get(self, request):
        return Response(permission_catalogue())


class AccessTokenViewSet(mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """`/me/tokens/`: the signed-in person's own access keys for AI assistants.

    Session sign-in only. An access key can never create or manage keys, so this is not left to
    the project default: the one authentication class is named here, and a `Bearer` header is
    simply not looked at. Any signed-in person may manage their own keys; nobody can see or revoke
    anyone else's (they are not in the queryset, so they are a 404).
    """

    authentication_classes = [SessionAuthentication401]
    permission_classes = [RolePermission]
    permission_map = {"list": (), "create": (), "destroy": ()}
    serializer_class = AccessTokenSerializer
    pagination_class = None
    filter_backends: list = []
    queryset = AccessToken.objects.all()

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # schema generation has no signed-in user
            return AccessToken.objects.none()
        # Keys only: an assistant that signed in is a *connection*, listed and ended on its own.
        return AccessToken.objects.filter(user=self.request.user, connection__isnull=True).order_by(
            "-created_at", "-id"
        )

    @extend_schema(
        description=(
            "The signed-in person's own access keys, newest first, including revoked and expired "
            "ones. A key itself is never included: it is shown once, when it is created."
        )
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(
        request=AccessTokenCreateSerializer,
        responses={201: AccessTokenCreatedSerializer},
        description=(
            "Create an access key. The key itself is in the `token` field of this response only: "
            "it is not stored and cannot be shown again."
        ),
    )
    def create(self, request):
        form = AccessTokenCreateSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        issued = create_token(request.user, **form.validated_data)
        data = {**AccessTokenCreatedSerializer(issued.token).data, "token": issued.secret}
        response = Response(data, status=status.HTTP_201_CREATED)
        add_never_cache_headers(response)  # the one response that holds a secret: never cached
        return response

    @extend_schema(
        request=None,
        responses={204: None},
        description="Revoke an access key at once. Revoking a key that is already revoked is fine.",
    )
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance):
        revoke_token(instance, self.request.user)
