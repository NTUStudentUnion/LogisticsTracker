from rest_framework import serializers

from apps.catalog.models import Committee
from apps.core.exceptions import DomainError

from .models import AccessToken, Role, TokenScope, TokenStatus, User
from .permissions import PERMISSIONS
from .services import (
    DEFAULT_TOKEN_EXPIRY_DAYS,
    TOKEN_EXPIRY_DAYS,
    TOKEN_NAME_MAX_LENGTH,
    clean_token_name,
)


class CommitteeRefSerializer(serializers.ModelSerializer):
    """What a person's own committees carry: enough for a picker to name and group them."""

    class Meta:
        model = Committee
        fields = ["id", "name", "full_name", "division"]


class RoleRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Role
        fields = ["id", "name"]


class MeSerializer(serializers.ModelSerializer):
    """The signed-in user, with everything the SPA needs to decide what to show."""

    role = RoleRefSerializer(read_only=True)
    committees = CommitteeRefSerializer(many=True, read_only=True)
    permissions = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "display_name",
            "display_name_confirmed",
            "phone",
            "telegram",
            "profile_completed",
            "theme",
            "role",
            "committees",
            "permissions",
        ]
        read_only_fields = fields

    def get_permissions(self, user: User) -> list[str]:
        return sorted(user.permission_codes)


class PermissionDefSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    group = serializers.CharField()
    description = serializers.CharField()


def permission_catalogue() -> list[dict]:
    return [
        {"code": p.code, "label": p.label, "group": p.group, "description": p.description}
        for p in PERMISSIONS
    ]


class AccessTokenSerializer(serializers.ModelSerializer):
    """One of the signed-in person's access keys. Never carries the key itself or its hash."""

    status = serializers.ChoiceField(choices=TokenStatus.choices, read_only=True)

    class Meta:
        model = AccessToken
        fields = [
            "id",
            "name",
            "prefix",
            "scope",
            "status",
            "expires_at",
            "created_at",
            "last_used_at",
            "revoked_at",
        ]
        read_only_fields = fields


class AccessTokenCreatedSerializer(AccessTokenSerializer):
    """The response to creating a key: the key, once, and then never again."""

    token = serializers.CharField(
        read_only=True,
        help_text="The key itself. It is shown here once and cannot be recovered; copy it now.",
    )

    class Meta(AccessTokenSerializer.Meta):
        fields = [*AccessTokenSerializer.Meta.fields, "token"]
        read_only_fields = fields


class AccessTokenCreateSerializer(serializers.Serializer):
    name = serializers.CharField(
        max_length=TOKEN_NAME_MAX_LENGTH, help_text="What the key is for, e.g. 'Laptop assistant'."
    )
    scope = serializers.ChoiceField(
        choices=TokenScope.choices,
        default=TokenScope.READ,
        help_text=(
            "Read only can look things up; read and act can also make requests and decisions."
        ),
    )
    expires_in_days = serializers.ChoiceField(
        choices=[(days, f"{days} days") for days in TOKEN_EXPIRY_DAYS],
        default=DEFAULT_TOKEN_EXPIRY_DAYS,
        help_text="How long the key works for. There is no key that never expires.",
    )

    def validate_name(self, value: str) -> str:
        try:
            return clean_token_name(value)
        except DomainError as exc:
            raise serializers.ValidationError(exc.message) from exc
