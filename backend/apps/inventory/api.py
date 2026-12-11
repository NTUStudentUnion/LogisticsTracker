from rest_framework import serializers

from apps.core.viewsets import AuditedModelViewSet

from .models import Item


class ItemSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    location_name = serializers.CharField(source="location.name", read_only=True)

    class Meta:
        model = Item
        fields = [
            "id",
            "name",
            "owner",
            "owner_name",
            "location",
            "location_name",
            "owned_qty",
            "damaged_qty",
            "remarks",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_name(self, value: str) -> str:
        return value.strip()

    def validate(self, attrs):
        instance = self.instance
        name = attrs.get("name", getattr(instance, "name", None))
        location = attrs.get("location", getattr(instance, "location", None))
        owned = attrs.get("owned_qty", getattr(instance, "owned_qty", 0))
        damaged = attrs.get("damaged_qty", getattr(instance, "damaged_qty", 0))

        if damaged > owned:
            raise serializers.ValidationError(
                {"damaged_qty": "Damaged quantity cannot exceed the owned quantity."}
            )
        clash = Item.objects.filter(name__iexact=name, location=location)
        if instance:
            clash = clash.exclude(pk=instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                {"name": "This item is already listed at this location. Edit that row instead."}
            )
        return attrs


class ItemViewSet(AuditedModelViewSet):
    """Union-owned equipment. Everyone with `inventory.view` can read; `inventory.manage` edits."""

    queryset = Item.objects.select_related("owner", "location")
    serializer_class = ItemSerializer
    audit_entity = "item"
    audit_fields = (
        "name",
        "owner",
        "location",
        "owned_qty",
        "damaged_qty",
        "remarks",
        "is_active",
    )
    filterset_fields = ["owner", "location", "is_active"]
    search_fields = ["name", "remarks"]
    ordering_fields = ["name", "owned_qty", "damaged_qty", "location__name", "updated_at"]
    permission_map = {
        "list": "inventory.view",
        "retrieve": "inventory.view",
        "create": "inventory.manage",
        "update": "inventory.manage",
        "partial_update": "inventory.manage",
        "destroy": "inventory.manage",
    }
