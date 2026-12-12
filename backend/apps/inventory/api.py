import django_filters
from django.db.models import Prefetch
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.cache import get_conditional_response
from django.utils.http import http_date
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.core.exceptions import DomainError
from apps.core.permissions import RolePermission
from apps.core.viewsets import AuditedModelViewSet
from apps.loans.stock import with_stock

from . import images, media, services
from .models import Item, ItemImage


# --- Photos ------------------------------------------------------------------------------------
def image_url(image: ItemImage, size: str) -> str:
    """The relative path of the authenticated endpoint that serves one size of a photo."""
    path = reverse("item-image-file", kwargs={"item_id": image.item_id, "image_id": image.pk})
    return f"{path}?size={size}"


class ItemImageUrlsSerializer(serializers.Serializer):
    thumb = serializers.CharField(help_text=f"At most {images.THUMB_EDGE} px on the longest edge.")
    full = serializers.CharField(help_text=f"At most {images.FULL_EDGE} px on the longest edge.")


class ItemImageSerializer(serializers.ModelSerializer):
    urls = serializers.SerializerMethodField()

    class Meta:
        model = ItemImage
        fields = ["id", "caption", "position", "width", "height", "urls", "created_at"]
        read_only_fields = fields

    @extend_schema_field(ItemImageUrlsSerializer)
    def get_urls(self, image: ItemImage) -> dict:
        return {size: image_url(image, size) for size in images.SIZES}


class ItemImageUploadSerializer(serializers.Serializer):
    file = serializers.FileField(
        allow_empty_file=False,
        help_text=f"A {images.ACCEPTED_TYPES_TEXT} photo, up to "
        f"{images.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.",
    )
    caption = serializers.CharField(
        max_length=images.CAPTION_MAX_LENGTH, required=False, allow_blank=True, default=""
    )


class ItemImageCaptionSerializer(serializers.Serializer):
    caption = serializers.CharField(max_length=images.CAPTION_MAX_LENGTH, allow_blank=True)


class ReorderImagesSerializer(serializers.Serializer):
    ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        max_length=images.MAX_IMAGES_PER_ITEM,
        help_text="Every photo id of the item, once each, in the order they should appear. "
        "The first becomes the cover.",
    )

    def validate_ids(self, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise serializers.ValidationError("List each photo once.")
        return value


# --- Items -------------------------------------------------------------------------------------
class ItemSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source="owner.name", read_only=True)
    location_name = serializers.CharField(source="location.name", read_only=True)
    on_loan = serializers.SerializerMethodField()
    reserved = serializers.SerializerMethodField()
    in_room = serializers.SerializerMethodField()
    available = serializers.SerializerMethodField()
    cover = serializers.SerializerMethodField()
    image_count = serializers.SerializerMethodField()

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
            "cover",
            "image_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    # `images` is prefetched in the viewset (one query for the whole page), already in order.
    def get_cover(self, obj) -> str | None:
        """The thumbnail URL of the first photo, or null when the item has none."""
        first = next(iter(obj.images.all()), None)
        return image_url(first, "thumb") if first else None

    def get_image_count(self, obj) -> int:
        return len(obj.images.all())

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


class ItemDetailSerializer(ItemSerializer):
    """One item with its photos in order (the first is the cover)."""

    images = ItemImageSerializer(many=True, read_only=True)

    class Meta(ItemSerializer.Meta):
        fields = [*ItemSerializer.Meta.fields, "images"]


class ItemFilter(django_filters.FilterSet):
    in_stock = django_filters.BooleanFilter(
        method="filter_in_stock", help_text="Only items with something still available to promise."
    )

    class Meta:
        model = Item
        fields = ["owner", "location", "is_active"]

    def filter_in_stock(self, queryset, name, value):
        return queryset.filter(available__gt=0) if value else queryset.filter(available__lte=0)


def item_queryset():
    """Every item with its derived stock numbers and its photos, in the order lists show them.

    Shared by the REST viewset and the MCP tools so that both show the same numbers. Django ignores
    `Meta.ordering` on grouped (aggregated) queries, so it orders explicitly. Photos are prefetched
    (one extra query for the page) rather than joined: a join would multiply the loan sums that
    `with_stock` aggregates."""
    return (
        with_stock(Item.objects.select_related("owner", "location"))
        .prefetch_related(Prefetch("images", queryset=ItemImage.objects.order_by("position", "id")))
        .order_by("name", "id")
    )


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

    def get_serializer_class(self):
        return ItemDetailSerializer if self.action == "retrieve" else ItemSerializer

    def get_queryset(self):
        return item_queryset()


# --- Photo endpoints ---------------------------------------------------------------------------
ITEM_ID = OpenApiParameter("item_id", OpenApiTypes.INT, OpenApiParameter.PATH)
IMAGE_ID = OpenApiParameter("image_id", OpenApiTypes.INT, OpenApiParameter.PATH)


class AnyAcceptNegotiation(DefaultContentNegotiation):
    """The photo file is not JSON, and browsers ask for images with all sorts of Accept headers,
    so never answer 406 for one. (Errors are still JSON.)"""

    def select_renderer(self, request, renderers, format_suffix=None):
        return renderers[0], renderers[0].media_type


class ItemImageViewSet(viewsets.GenericViewSet):
    """Photos of one item, at `/items/{item_id}/images/`. Everyone with `inventory.view` can see
    them; `inventory.manage` uploads, captions, reorders and deletes. There is no media URL: the
    bytes come from `.../{image_id}/file/`, which checks the permission on every request."""

    serializer_class = ItemImageSerializer
    permission_classes = [RolePermission]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    lookup_url_kwarg = "image_id"
    lookup_value_regex = "[0-9]+"
    filter_backends: list = []
    pagination_class = None
    permission_map = {
        "list": "inventory.view",
        "file": "inventory.view",
        "create": "inventory.manage",
        "partial_update": "inventory.manage",
        "destroy": "inventory.manage",
        "reorder": "inventory.manage",
    }

    def get_parsers(self):
        # Only the upload takes a multipart body; everything else is JSON like the rest of the API.
        # (`action` is not set yet when DRF asks for the parsers, so go by the HTTP method.)
        action_name = getattr(self, "action", None)
        if action_name is None and getattr(self, "request", None) is not None:
            action_name = self.action_map.get(self.request.method.lower())
        return [MultiPartParser()] if action_name == "create" else [JSONParser()]

    def perform_authentication(self, request):
        # Session authentication checks CSRF, which reads (and so parses) a POST body. Refuse a
        # body that is far too big before anything is spooled to disk.
        if self.action == "create":
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = 0
            if length > images.MAX_REQUEST_BYTES:
                raise images.too_large_upload()
        super().perform_authentication(request)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # schema generation has no real URL
            return ItemImage.objects.none()
        return ItemImage.objects.filter(item_id=self.kwargs["item_id"])

    def get_item(self) -> Item:
        return get_object_or_404(Item, pk=self.kwargs["item_id"])

    @extend_schema(
        summary="List an item's photos",
        description="In display order; the first is the cover. A plain array (at most "
        f"{images.MAX_IMAGES_PER_ITEM} photos).",
        parameters=[ITEM_ID],
        responses=ItemImageSerializer(many=True),
    )
    def list(self, request, *args, **kwargs):
        self.get_item()
        return Response(self.get_serializer(self.get_queryset(), many=True).data)

    @extend_schema(
        summary="Upload a photo",
        description=f"Multipart upload of one JPEG, PNG or WebP photo (field `file`, up to "
        f"{images.MAX_UPLOAD_BYTES // (1024 * 1024)} MB) with an optional `caption`. It is "
        "re-encoded as WebP with all metadata removed, and added after the existing photos. "
        f"An item holds at most {images.MAX_IMAGES_PER_ITEM} photos (409 `image_limit`).",
        request={"multipart/form-data": ItemImageUploadSerializer},
        parameters=[ITEM_ID],
        responses={201: ItemImageSerializer},
    )
    def create(self, request, *args, **kwargs):
        item = self.get_item()
        body = ItemImageUploadSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        upload = body.validated_data["file"]
        if upload.size > images.MAX_UPLOAD_BYTES:
            raise images.too_large_upload()
        image = services.add_image(
            item_id=item.pk,
            user=request.user,
            data=upload.read(),
            caption=body.validated_data["caption"],
        )
        return Response(self.get_serializer(image).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        summary="Change a photo's caption",
        description="Only the caption can be changed here. Use reorder to change the order.",
        parameters=[ITEM_ID, IMAGE_ID],
        request=ItemImageCaptionSerializer,
        responses=ItemImageSerializer,
    )
    def partial_update(self, request, *args, **kwargs):
        image = self.get_object()
        body = ItemImageCaptionSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        if "caption" in body.validated_data:
            image = services.set_caption(image, request.user, body.validated_data["caption"])
        return Response(self.get_serializer(image).data)

    @extend_schema(
        summary="Delete a photo",
        description="Removes the photo and its stored files; the later photos move up.",
        parameters=[ITEM_ID, IMAGE_ID],
        responses={204: None},
    )
    def destroy(self, request, *args, **kwargs):
        services.delete_image(self.get_object(), request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        summary="Reorder an item's photos",
        description="Send every photo id of the item once, in the new order. The first "
        "becomes the cover. 409 `images_changed` if the set no longer matches.",
        request=ReorderImagesSerializer,
        parameters=[ITEM_ID],
        responses=ItemImageSerializer(many=True),
    )
    @action(detail=False, methods=["post"])
    def reorder(self, request, *args, **kwargs):
        item = self.get_item()
        body = ReorderImagesSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        ordered = services.reorder_images(item.pk, request.user, body.validated_data["ids"])
        return Response(self.get_serializer(ordered, many=True).data)

    @extend_schema(
        summary="Get a photo's image file",
        description="The only way to read photo bytes: it checks `inventory.view` on every "
        "request and streams the WebP from storage. Cacheable per browser, with ETag and "
        "Last-Modified (304 supported).",
        parameters=[
            ITEM_ID,
            IMAGE_ID,
            OpenApiParameter(
                "size",
                OpenApiTypes.STR,
                OpenApiParameter.QUERY,
                enum=[*images.SIZES],
                default="thumb",
                description="`thumb` (at most 400 px, for lists) or `full` (at most 2048 px).",
            ),
        ],
        responses={(200, images.CONTENT_TYPE): OpenApiTypes.BINARY},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="file",
        url_name="file",
        content_negotiation_class=AnyAcceptNegotiation,
    )
    def file(self, request, *args, **kwargs):
        image = self.get_object()
        size = request.query_params.get("size", "thumb")
        if size not in images.SIZES:
            raise DomainError("Size must be thumb or full.", code="bad_size")
        # A photo's bytes never change (a new upload is a new row), so these validators are exact.
        etag = f'"{image.token.hex}-{size}"'
        last_modified = int(image.created_at.timestamp())
        response = get_conditional_response(request, etag=etag, last_modified=last_modified)
        if response is None:
            key = image.thumb_key if size == "thumb" else image.full_key
            try:
                response = FileResponse(
                    media.open_for_reading(key), content_type=images.CONTENT_TYPE
                )
            except FileNotFoundError:
                raise DomainError(
                    "The photo file is missing. Upload it again.",
                    code="file_missing",
                    status_code=status.HTTP_404_NOT_FOUND,
                ) from None
            response["Content-Disposition"] = "inline"
        response["ETag"] = etag
        response["Last-Modified"] = http_date(last_modified)
        response["Cache-Control"] = "private, max-age=86400"
        response["X-Content-Type-Options"] = "nosniff"
        return response
