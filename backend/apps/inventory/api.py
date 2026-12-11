import django_filters
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.viewsets import AuditedModelViewSet
from apps.loans.stock import with_stock

from .models import Item


class ItemSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    location_name = serializers.CharField(source="location.name", read_only=True)
    on_loan = serializers.SerializerMethodField()
    reserved = serializers.SerializerMethodField()
    in_room = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()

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
            "on_loan",
            "reserved",
            "in_room",
            "available",
            "remarks",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    # The loan-derived numbers come from the annotated queryset; in_room and available are
    # recomputed from the (possibly just-edited) quantities so a PATCH response is never stale.
    @extend_schema_field(int)
    def get_on_loan(self, obj) -> int:
        return getattr(obj, "on_loan", 0)

    @extend_schema_field(int)
    def get_reserved(self, obj) -> int:
        return getattr(obj, "reserved", 0)

    @extend_schema_field(int)
    def get_in_room(self, obj) -> int:
        return obj.owned_qty - self.get_on_loan(obj) - obj.damaged_qty

    @extend_schema_field(int)
    def get_available(self, obj) -> int:
        return self.get_in_room(obj) - self.get_reserved(obj)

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
        if instance is not None:
            on_loan = getattr(instance, "on_loan", 0)
            if owned - damaged < on_loan:
                raise serializers.ValidationError(
                    {
                        "owned_qty": f"{on_loan} are out on loan, so at least "
                        f"{on_loan + damaged} must be owned (including damaged)."
                    }
                )
            retiring = "is_active" in attrs and not attrs["is_active"] and instance.is_active
            if retiring and (on_loan or getattr(instance, "reserved", 0)):
                raise serializers.ValidationError(
                    {"is_active": "Items on loan or reserved cannot be retired yet."}
                )
        return attrs


class ItemFilter(django_filters.FilterSet):
    in_stock = django_filters.BooleanFilter(
        method="filter_in_stock", help_text="Only items with something still available to promise."
    )

    class Meta:
        model = Item
        fields = ["owner", "location", "is_active"]

    def filter_in_stock(self, queryset, name, value):
        return queryset.filter(available__gt=0) if value else queryset.filter(available__lte=0)


class ItemViewSet(AuditedModelViewSet):
    """Union-owned equipment. Everyone with `inventory.view` can read; `inventory.manage` edits."""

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
    filterset_class = ItemFilter
    search_fields = ["name", "remarks"]
    ordering_fields = [
        "name",
        "owned_qty",
        "damaged_qty",
        "in_room",
        "available",
        "location__name",
        "updated_at",
    ]
    permission_map = {
        "list": "inventory.view",
        "retrieve": "inventory.view",
        "create": "inventory.manage",
        "update": "inventory.manage",
        "partial_update": "inventory.manage",
        "destroy": "inventory.manage",
    }

    def get_queryset(self):
        # Django ignores Meta.ordering on grouped (aggregated) queries, so order explicitly.
        return with_stock(Item.objects.select_related("owner", "location")).order_by("name", "id")
