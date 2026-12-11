from django.db import transaction
from rest_framework import serializers

from apps.core.viewsets import AuditedModelViewSet

from .models import Committee, Condition, Location

READ_ANY = ()  # any signed-in user may read the lists


class CommitteeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Committee
        fields = ["id", "name", "is_operations", "is_default_owner", "is_active"]

    def validate_name(self, value):
        value = value.strip()
        clash = Committee.objects.filter(name__iexact=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A committee with this name already exists.")
        return value

    @transaction.atomic
    def save(self, **kwargs):
        committee = super().save(**kwargs)
        if committee.is_default_owner:  # at most one default owner
            Committee.objects.exclude(pk=committee.pk).update(is_default_owner=False)
        return committee


class LocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Location
        fields = ["id", "name", "is_active"]

    def validate_name(self, value):
        value = value.strip()
        clash = Location.objects.filter(name__iexact=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A location with this name already exists.")
        return value


class ConditionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Condition
        fields = ["id", "name", "stock_effect", "sort_order", "is_active"]

    def validate_name(self, value):
        value = value.strip()
        clash = Condition.objects.filter(name__iexact=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A condition with this name already exists.")
        return value


class _ListViewSet(AuditedModelViewSet):
    """Small reference lists: unpaginated, readable by everyone, editable with catalog.manage."""

    pagination_class = None
    filterset_fields = ["is_active"]
    search_fields = ["name"]
    permission_map = {
        "list": READ_ANY,
        "retrieve": READ_ANY,
        "create": "catalog.manage",
        "update": "catalog.manage",
        "partial_update": "catalog.manage",
        "destroy": "catalog.manage",
    }


class CommitteeViewSet(_ListViewSet):
    queryset = Committee.objects.all()
    serializer_class = CommitteeSerializer
    audit_entity = "committee"
    audit_fields = ("name", "is_operations", "is_default_owner", "is_active")


class LocationViewSet(_ListViewSet):
    queryset = Location.objects.all()
    serializer_class = LocationSerializer
    audit_entity = "location"
    audit_fields = ("name", "is_active")


class ConditionViewSet(_ListViewSet):
    queryset = Condition.objects.all()
    serializer_class = ConditionSerializer
    audit_entity = "condition"
    audit_fields = ("name", "stock_effect", "sort_order", "is_active")
