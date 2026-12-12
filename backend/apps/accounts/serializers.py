from rest_framework import serializers

from apps.catalog.models import Committee

from .models import Role, User
from .permissions import PERMISSIONS


class CommitteeRefSerializer(serializers.ModelSerializer):
    class Meta:
        model = Committee
        fields = ["id", "name"]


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
            "phone",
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
