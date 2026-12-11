from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps import audit

from .models import SiteSettings
from .permissions import RolePermission
from .viewsets import diff, snapshot

SETTINGS_FIELDS = (
    "organisation_name",
    "operations_email",
    "loan_default_days",
    "due_soon_days",
    "overdue_repeat_days",
    "storage_reminder_days",
    "low_stock_threshold",
    "reminder_hour",
    "digest_weekday",
)


class SiteSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteSettings
        fields = list(SETTINGS_FIELDS)


class SiteSettingsView(generics.RetrieveUpdateAPIView):
    """Tunable system settings (reminder timing and so on)."""

    serializer_class = SiteSettingsSerializer
    permission_classes = [RolePermission]
    permission_map = {
        "get": "settings.manage",
        "put": "settings.manage",
        "patch": "settings.manage",
    }
    pagination_class = None

    def get_object(self):
        return SiteSettings.load()

    def perform_update(self, serializer):
        before = snapshot(serializer.instance, SETTINGS_FIELDS)
        obj = serializer.save()
        changes = diff(before, snapshot(obj, SETTINGS_FIELDS))
        if changes:
            audit.record(self.request.user, "settings.updated", obj, "Updated settings", changes)


class PublicSettingsSerializer(serializers.Serializer):
    organisation_name = serializers.CharField()
    operations_email = serializers.EmailField(allow_blank=True)
    loan_default_days = serializers.IntegerField()


class PublicSettingsView(APIView):
    """The few settings every signed-in user needs (contact address, default loan length)."""

    permission_classes = [RolePermission]
    permission_map = {"get": ()}

    @extend_schema(responses=PublicSettingsSerializer)
    def get(self, request):
        s = SiteSettings.load()
        return Response(
            {
                "organisation_name": s.organisation_name,
                "operations_email": s.operations_email,
                "loan_default_days": s.loan_default_days,
            }
        )
