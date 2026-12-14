import django_filters
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.scope import can_act_for_committee, scope_to_committees
from apps.catalog.models import Committee, Location
from apps.core.limits import FREE_TEXT_MAX_LENGTH, NOTE_MAX_LENGTH
from apps.core.permissions import RolePermission

from . import services
from .models import OPEN_STATUSES, StorageDirection, StorageEntry, StorageStatus
from .stock import stored_items

VIEW_CODES = ("storage.view", "storage.view_all", "storage.manage")
VIEW_ALL_CODES = ("storage.view_all", "storage.manage")
REQUEST_CODES = ("storage.request", "storage.manage")


# --- Output --------------------------------------------------------------------------------------
class StorageActionsSerializer(serializers.Serializer):
    """What the signed-in user may do with this entry right now."""

    approve = serializers.BooleanField()
    reject = serializers.BooleanField()
    complete = serializers.BooleanField()
    cancel = serializers.BooleanField()
    edit = serializers.BooleanField()


def allowed_actions(entry: StorageEntry, user) -> dict[str, bool]:
    manager = user.has_permission("storage.manage")
    own = entry.committee_id in user.committee_ids and user.has_permission("storage.request")
    open_ = entry.status in OPEN_STATUSES
    return {
        "approve": manager and entry.status == StorageStatus.REQUESTED,
        "reject": manager and entry.status == StorageStatus.REQUESTED,
        "complete": manager and open_,
        "cancel": open_ and (manager or own),
        "edit": (manager and (open_ or entry.status == StorageStatus.COMPLETED))
        or (own and entry.status == StorageStatus.REQUESTED),
    }


class StorageEntrySerializer(serializers.ModelSerializer):
    reference = serializers.CharField(read_only=True)
    committee_name = serializers.CharField(source="committee.name", read_only=True)
    location_name = serializers.CharField(source="location.name", read_only=True)
    requested_by_name = serializers.CharField(
        source="requested_by.display_name", read_only=True, default=""
    )
    decided_by_name = serializers.CharField(
        source="decided_by.display_name", read_only=True, default=""
    )
    completed_by_name = serializers.CharField(
        source="completed_by.display_name", read_only=True, default=""
    )
    days_past_removal = serializers.IntegerField(read_only=True)
    actions = serializers.SerializerMethodField()

    class Meta:
        model = StorageEntry
        fields = [
            "id",
            "reference",
            "status",
            "direction",
            "committee",
            "committee_name",
            "name",
            "qty",
            "location",
            "location_name",
            "contact_name",
            "contact_email",
            "remove_by",
            "days_past_removal",
            "remarks",
            "requested_by_name",
            "decided_by_name",
            "decided_at",
            "decision_note",
            "completed_by_name",
            "completed_at",
            "date",
            "actions",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    @extend_schema_field(StorageActionsSerializer)
    def get_actions(self, entry: StorageEntry):
        return allowed_actions(entry, self.context["request"].user)


# --- Input ---------------------------------------------------------------------------------------
class StorageCreateSerializer(serializers.Serializer):
    committee = serializers.PrimaryKeyRelatedField(
        queryset=Committee.objects.filter(is_active=True)
    )
    direction = serializers.ChoiceField(choices=StorageDirection.choices)
    name = serializers.CharField(max_length=120)
    qty = serializers.IntegerField(min_value=1)
    location = serializers.PrimaryKeyRelatedField(queryset=Location.objects.filter(is_active=True))
    contact_name = serializers.CharField(max_length=120)
    contact_email = serializers.EmailField(required=False, allow_blank=True, default="")
    remove_by = serializers.DateField(required=False, allow_null=True, default=None)
    remarks = serializers.CharField(
        max_length=FREE_TEXT_MAX_LENGTH, required=False, allow_blank=True, default=""
    )
    record_now = serializers.BooleanField(
        default=False, help_text="OSC only: record it as already done."
    )
    date = serializers.DateField(required=False, allow_null=True)


class StorageUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    qty = serializers.IntegerField(min_value=1, required=False)
    location = serializers.PrimaryKeyRelatedField(
        queryset=Location.objects.filter(is_active=True), required=False
    )
    contact_name = serializers.CharField(max_length=120, required=False)
    contact_email = serializers.EmailField(required=False, allow_blank=True)
    remove_by = serializers.DateField(required=False, allow_null=True)
    remarks = serializers.CharField(
        max_length=FREE_TEXT_MAX_LENGTH, required=False, allow_blank=True
    )


class NoteSerializer(serializers.Serializer):
    note = serializers.CharField(
        max_length=NOTE_MAX_LENGTH, required=False, allow_blank=True, default=""
    )


class CompleteSerializer(serializers.Serializer):
    date = serializers.DateField(required=False, allow_null=True)


class StoredItemSerializer(serializers.Serializer):
    """One item a committee currently has in the store room (derived from the ledger)."""

    committee = serializers.IntegerField()
    committee_name = serializers.CharField()
    location = serializers.IntegerField()
    location_name = serializers.CharField()
    name = serializers.CharField()
    stored_qty = serializers.IntegerField()
    last_put_in = serializers.DateField(allow_null=True)


# --- Filters -----------------------------------------------------------------------------------
class StorageEntryFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=StorageStatus.choices)
    open = django_filters.BooleanFilter(
        method="filter_open", help_text="Still waiting or approved."
    )

    class Meta:
        model = StorageEntry
        fields = ["committee", "location", "direction", "requested_by"]

    def filter_open(self, queryset, name, value):
        if value:
            return queryset.filter(status__in=OPEN_STATUSES)
        return queryset.exclude(status__in=OPEN_STATUSES)


# --- Views ---------------------------------------------------------------------------------------
def entry_queryset(user):
    """The storage entries `user` may see, newest first. Shared by the REST viewset and the MCP
    tools, so both apply the same committee scope."""
    queryset = StorageEntry.objects.select_related(
        "committee", "location", "requested_by", "decided_by", "completed_by"
    )
    return scope_to_committees(user, queryset, view_all=VIEW_ALL_CODES)


def stored_item_rows(user, *, committee=None, location=None, search="") -> list[dict]:
    """What `user` may see of the committees' stored items, as `StoredItemSerializer` rows.

    `committee` and `location` are ids; `search` is part of the item name. Shared by the REST view
    and the MCP tools."""
    entries = scope_to_committees(user, StorageEntry.objects.all(), view_all=VIEW_ALL_CODES)
    if committee is not None:
        entries = entries.filter(committee=committee)
    if location is not None:
        entries = entries.filter(location=location)
    search = search.strip()
    if search:
        entries = entries.filter(name__icontains=search)
    return [
        {
            "committee": row["committee"],
            "committee_name": row["committee__name"],
            "location": row["location"],
            "location_name": row["location__name"],
            "name": row["item_name"],
            "stored_qty": row["stored_qty"],
            "last_put_in": row["last_put_in"],
        }
        for row in stored_items(entries)
    ]


class StorageEntryViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """The storage ledger: requests and records of items put in or taken out. Entries are never
    deleted: cancel a request instead, so the history stays."""

    serializer_class = StorageEntrySerializer
    permission_classes = [RolePermission]
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = StorageEntryFilter
    search_fields = ["name", "contact_name", "committee__name", "remarks"]
    ordering_fields = ["created_at", "date", "remove_by", "status", "qty"]
    permission_map = {
        "list": VIEW_CODES,
        "retrieve": VIEW_CODES,
        "create": REQUEST_CODES,
        "partial_update": REQUEST_CODES,
        "cancel": REQUEST_CODES,
        "approve": "storage.manage",
        "reject": "storage.manage",
        "complete": "storage.manage",
    }

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # schema generation has no real user
            return StorageEntry.objects.none()
        return entry_queryset(self.request.user)

    def _manager(self) -> bool:
        return self.request.user.has_permission("storage.manage")

    def _require_own_or_manager(self, committee_id: int) -> None:
        if not can_act_for_committee(self.request.user, committee_id, manage="storage.manage"):
            raise PermissionDenied("You can only act for your own committees.")

    def _respond(self, entry: StorageEntry, code: int = status.HTTP_200_OK) -> Response:
        entry = self.get_queryset().get(pk=entry.pk)
        context = self.get_serializer_context()
        return Response(StorageEntrySerializer(entry, context=context).data, status=code)

    @extend_schema(request=StorageCreateSerializer, responses={201: StorageEntrySerializer})
    def create(self, request, *args, **kwargs):
        body = StorageCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        self._require_own_or_manager(data["committee"].pk)
        if data["record_now"] and not self._manager():
            raise PermissionDenied(
                "Only the Operations Support Committee can record a finished entry."
            )
        entry = services.create_entry(
            user=request.user,
            committee=data["committee"],
            name=data["name"],
            location=data["location"],
            direction=data["direction"],
            qty=data["qty"],
            contact_name=data["contact_name"],
            contact_email=data["contact_email"],
            remove_by=data["remove_by"],
            remarks=data["remarks"],
            record_now=data["record_now"],
            date_done=data.get("date"),
        )
        return self._respond(entry, status.HTTP_201_CREATED)

    @extend_schema(request=StorageUpdateSerializer, responses=StorageEntrySerializer)
    def partial_update(self, request, *args, **kwargs):
        entry = self.get_object()
        self._require_own_or_manager(entry.committee_id)
        body = StorageUpdateSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        entry = services.update_entry(
            entry, request.user, changes=dict(body.validated_data), manager=self._manager()
        )
        return self._respond(entry)

    @extend_schema(request=NoteSerializer, responses=StorageEntrySerializer)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        body = NoteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        entry = services.approve(self.get_object(), request.user, note=body.validated_data["note"])
        return self._respond(entry)

    @extend_schema(request=NoteSerializer, responses=StorageEntrySerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        body = NoteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        entry = services.reject(self.get_object(), request.user, note=body.validated_data["note"])
        return self._respond(entry)

    @extend_schema(request=NoteSerializer, responses=StorageEntrySerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        entry = self.get_object()
        self._require_own_or_manager(entry.committee_id)
        body = NoteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        entry = services.cancel(
            entry, request.user, note=body.validated_data["note"], by_requester=not self._manager()
        )
        return self._respond(entry)

    @extend_schema(request=CompleteSerializer, responses=StorageEntrySerializer)
    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        body = CompleteSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        entry = services.complete(
            self.get_object(), request.user, date_done=body.validated_data.get("date")
        )
        return self._respond(entry)


class StoredItemsView(APIView):
    """What each committee currently has in the store room, derived from completed entries."""

    permission_classes = [RolePermission]
    permission_map = {"get": VIEW_CODES}

    @extend_schema(
        responses=StoredItemSerializer(many=True),
        parameters=[
            OpenApiParameter("committee", int, description="Only this committee's items."),
            OpenApiParameter("location", int, description="Only items at this location."),
            OpenApiParameter("search", str, description="Part of the item name."),
        ],
    )
    def get(self, request):
        ids = {}
        for param in ("committee", "location"):
            value = request.query_params.get(param)
            if value and value.isdigit():
                ids[param] = int(value)
        rows = stored_item_rows(request.user, search=request.query_params.get("search", ""), **ids)
        return Response(StoredItemSerializer(rows, many=True).data)
