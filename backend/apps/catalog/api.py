from django.db import transaction
from rest_framework import serializers

from apps.core.viewsets import AuditedModelViewSet

from .models import Committee, Condition, Location

READ_ANY = ()  # any signed-in user may read the lists


def _other_committees(instance):
    others = Committee.objects.all()
    return others.exclude(pk=instance.pk) if instance else others


class CommitteeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Committee
        fields = [
            "id",
            "name",
            "full_name",
            "division",
            "is_operations",
            "is_default_owner",
            "is_active",
        ]

    def validate_name(self, value):
        value = value.strip()
        if _other_committees(self.instance).filter(name__iexact=value).exists():
            raise serializers.ValidationError("A committee with this name already exists.")
        return value

    def validate_full_name(self, value):
        value = value.strip()
        # Pickers show the full name beside the short one, so two committees may not answer to one
        # name (a short name that is another's full name would make the picker ambiguous).
        if value and _other_committees(self.instance).filter(full_name__iexact=value).exists():
            raise serializers.ValidationError("A committee with this full name already exists.")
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
    audit_fields = (
        "name",
        "full_name",
        "division",
        "is_operations",
        "is_default_owner",
        "is_active",
    )
    filterset_fields = ["is_active", "division"]
    search_fields = ["name", "full_name"]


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
