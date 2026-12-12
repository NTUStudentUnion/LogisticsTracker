import django_filters
from rest_framework import mixins, serializers, viewsets

from apps.core.permissions import RolePermission

from .models import AuditEntry


class AuditEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditEntry
        fields = [
            "id",
            "created_at",
            "actor",
            "actor_label",
            "action",
            "entity_type",
            "entity_id",
            "summary",
            "changes",
            "via",
        ]
        read_only_fields = fields


class AuditFilter(django_filters.FilterSet):
    action = django_filters.CharFilter(lookup_expr="istartswith")
    after = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="gte")
    before = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="lte")

    class Meta:
        model = AuditEntry
        fields = ["action", "entity_type", "entity_id", "actor"]


class AuditViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Read-only audit trail."""

    queryset = AuditEntry.objects.all()
    serializer_class = AuditEntrySerializer
    permission_classes = [RolePermission]
    permission_map = {"list": "audit.view", "retrieve": "audit.view"}
    filterset_class = AuditFilter
    search_fields = ["summary", "actor_label", "action", "via"]
    ordering_fields = ["created_at"]
