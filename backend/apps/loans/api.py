import django_filters
from django.utils import timezone
from drf_spectacular.utils import extend_schema, extend_schema_field
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.accounts.scope import can_act_for_committee, scope_to_committees
from apps.catalog.models import Committee, Condition
from apps.core.limits import FREE_TEXT_MAX_LENGTH, MAX_LINES, NOTE_MAX_LENGTH
from apps.core.permissions import RolePermission
from apps.inventory.models import Item

from . import services
from .models import (
    OPEN_STATUSES,
    OUT_STATUSES,
    PRE_ISSUE_STATUSES,
    Loan,
    LoanLine,
    LoanReturn,
    LoanStatus,
)

VIEW_CODES = ("loans.view", "loans.view_all", "loans.manage")
VIEW_ALL_CODES = ("loans.view_all", "loans.manage")
REQUEST_CODES = ("loans.request", "loans.manage")


# --- Output --------------------------------------------------------------------------------------
class LoanLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source="item.name", read_only=True)
    location_name = serializers.CharField(source="item.location.name", read_only=True)
    outstanding = serializers.IntegerField(read_only=True)

    class Meta:
        model = LoanLine
        fields = ["id", "item", "item_name", "location_name", "qty", "returned_qty", "outstanding"]
        read_only_fields = fields


class LoanReturnSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source="line.item.name", read_only=True)
    condition_name = serializers.CharField(source="condition.name", read_only=True)
    recorded_by_name = serializers.CharField(
        source="recorded_by.display_name", read_only=True, default=""
    )

    class Meta:
        model = LoanReturn
        fields = [
            "id",
            "line",
            "item_name",
            "qty",
            "date",
            "condition",
            "condition_name",
            "remarks",
            "recorded_by_name",
            "created_at",
        ]
        read_only_fields = fields


class LoanActionsSerializer(serializers.Serializer):
    """What the signed-in user may do with this loan right now."""

    approve = serializers.BooleanField()
    reject = serializers.BooleanField()
    issue = serializers.BooleanField()
    record_return = serializers.BooleanField()
    cancel = serializers.BooleanField()
    edit = serializers.BooleanField()


def allowed_actions(loan: Loan, user) -> dict[str, bool]:
    manager = user.has_permission("loans.manage")
    own = loan.committee_id in user.committee_ids and user.has_permission("loans.request")
    pre = loan.status in PRE_ISSUE_STATUSES
    return {
        "approve": manager and loan.status == LoanStatus.REQUESTED,
        "reject": manager and loan.status == LoanStatus.REQUESTED,
        "issue": manager and pre,
        "record_return": manager and loan.is_out,
        "cancel": pre and (manager or own),
        "edit": (manager and (pre or loan.is_out)) or (own and loan.status == LoanStatus.REQUESTED),
    }


class LoanSerializer(serializers.ModelSerializer):
    reference = serializers.CharField(read_only=True)
    committee_name = serializers.CharField(source="committee.name", read_only=True)
    requested_by_name = serializers.CharField(
        source="requested_by.display_name", read_only=True, default=""
    )
    decided_by_name = serializers.CharField(
        source="decided_by.display_name", read_only=True, default=""
    )
    issued_by_name = serializers.CharField(
        source="issued_by.display_name", read_only=True, default=""
    )
    is_overdue = serializers.BooleanField(read_only=True)
    days_overdue = serializers.IntegerField(read_only=True)
    lines = LoanLineSerializer(many=True, read_only=True)
    returns = serializers.SerializerMethodField()
    actions = serializers.SerializerMethodField()

    class Meta:
        model = Loan
        fields = [
            "id",
            "reference",
            "status",
            "committee",
            "committee_name",
            "requested_by",
            "requested_by_name",
            "contact_name",
            "contact_email",
            "contact_phone",
            "purpose",
            "needed_from",
            "due_date",
            "date_out",
            "is_overdue",
            "days_overdue",
            "decided_by_name",
            "decided_at",
            "decision_note",
            "issued_by_name",
            "returned_at",
            "remarks",
            "lines",
            "returns",
            "actions",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    @extend_schema_field(LoanReturnSerializer(many=True))
    def get_returns(self, loan: Loan):
        records = [r for line in loan.lines.all() for r in line.returns.all()]
        records.sort(key=lambda r: (r.date, r.pk))
        return LoanReturnSerializer(records, many=True).data

    @extend_schema_field(LoanActionsSerializer)
    def get_actions(self, loan: Loan):
        return allowed_actions(loan, self.context["request"].user)


# --- Input ---------------------------------------------------------------------------------------
class LineInputSerializer(serializers.Serializer):
    item = serializers.PrimaryKeyRelatedField(queryset=Item.objects.all())
    qty = serializers.IntegerField(min_value=1)


class LoanCreateSerializer(serializers.Serializer):
    committee = serializers.PrimaryKeyRelatedField(
        queryset=Committee.objects.filter(is_active=True)
    )
    contact_name = serializers.CharField(max_length=120)
    contact_email = serializers.EmailField(required=False, allow_blank=True, default="")
    contact_phone = serializers.CharField(
        max_length=40, required=False, allow_blank=True, default=""
    )
    purpose = serializers.CharField(
        max_length=FREE_TEXT_MAX_LENGTH, required=False, allow_blank=True, default=""
    )
    needed_from = serializers.DateField()
    due_date = serializers.DateField()
    remarks = serializers.CharField(
        max_length=FREE_TEXT_MAX_LENGTH, required=False, allow_blank=True, default=""
    )
    lines = LineInputSerializer(many=True, max_length=MAX_LINES)
    issue_now = serializers.BooleanField(
        default=False, help_text="OSC only: record the loan as already handed over."
    )
    date_out = serializers.DateField(required=False, allow_null=True)


class LoanUpdateSerializer(serializers.Serializer):
    contact_name = serializers.CharField(max_length=120, required=False)
    contact_email = serializers.EmailField(required=False, allow_blank=True)
    contact_phone = serializers.CharField(max_length=40, required=False, allow_blank=True)
    purpose = serializers.CharField(
        max_length=FREE_TEXT_MAX_LENGTH, required=False, allow_blank=True
    )
    needed_from = serializers.DateField(required=False)
    due_date = serializers.DateField(required=False)
    remarks = serializers.CharField(
        max_length=FREE_TEXT_MAX_LENGTH, required=False, allow_blank=True
    )
    lines = LineInputSerializer(many=True, required=False, max_length=MAX_LINES)


class ApproveSerializer(serializers.Serializer):
    class LineQty(serializers.Serializer):
        line = serializers.IntegerField()
        qty = serializers.IntegerField(min_value=1)

    note = serializers.CharField(
        max_length=NOTE_MAX_LENGTH, required=False, allow_blank=True, default=""
    )
    lines = LineQty(many=True, required=False, max_length=MAX_LINES)


class ReasonSerializer(serializers.Serializer):
    note = serializers.CharField(
        max_length=NOTE_MAX_LENGTH, required=False, allow_blank=True, default=""
    )


class IssueSerializer(serializers.Serializer):
    date_out = serializers.DateField(required=False, allow_null=True)


class ReturnEntrySerializer(serializers.Serializer):
    line = serializers.PrimaryKeyRelatedField(queryset=LoanLine.objects.all())
    qty = serializers.IntegerField(min_value=1)
    condition = serializers.PrimaryKeyRelatedField(queryset=Condition.objects.all())
    date = serializers.DateField(required=False)
    remarks = serializers.CharField(max_length=240, required=False, allow_blank=True, default="")


class ReturnSerializer(serializers.Serializer):
    returns = ReturnEntrySerializer(many=True, max_length=MAX_LINES)


# --- Filters -----------------------------------------------------------------------------------
class LoanFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=LoanStatus.choices)
    open = django_filters.BooleanFilter(method="filter_open", help_text="Not yet closed.")
    overdue = django_filters.BooleanFilter(method="filter_overdue")
    due_before = django_filters.DateFilter(field_name="due_date", lookup_expr="lte")
    due_after = django_filters.DateFilter(field_name="due_date", lookup_expr="gte")
    item = django_filters.NumberFilter(field_name="lines__item", distinct=True)

    class Meta:
        model = Loan
        fields = ["committee", "requested_by"]

    def filter_open(self, queryset, name, value):
        return (
            queryset.filter(status__in=OPEN_STATUSES)
            if value
            else queryset.exclude(status__in=OPEN_STATUSES)
        )

    def filter_overdue(self, queryset, name, value):
        overdue = {"status__in": OUT_STATUSES, "due_date__lt": timezone.localdate()}
        return queryset.filter(**overdue) if value else queryset.exclude(**overdue)


# --- Views ---------------------------------------------------------------------------------------
def loan_queryset(user):
    """The loans `user` may see, with everything the serializer reads already fetched, newest
    first. Shared by the REST viewset and the MCP tools, so both apply the same committee scope."""
    queryset = Loan.objects.select_related(
        "committee", "requested_by", "decided_by", "issued_by"
    ).prefetch_related(
        "lines__item__location", "lines__returns__condition", "lines__returns__recorded_by"
    )
    return scope_to_committees(user, queryset, view_all=VIEW_ALL_CODES)


class LoanViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Loans and loan requests. There is no delete: cancel a loan instead, so history stays."""

    serializer_class = LoanSerializer
    permission_classes = [RolePermission]
    http_method_names = ["get", "post", "patch", "head", "options"]
    filterset_class = LoanFilter
    search_fields = ["contact_name", "purpose", "committee__name", "lines__item__name"]
    ordering_fields = ["created_at", "due_date", "needed_from", "date_out", "status"]
    permission_map = {
        "list": VIEW_CODES,
        "retrieve": VIEW_CODES,
        "create": REQUEST_CODES,
        "partial_update": REQUEST_CODES,
        "cancel": REQUEST_CODES,
        "approve": "loans.manage",
        "reject": "loans.manage",
        "issue": "loans.manage",
        "record_return": "loans.manage",
    }

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # schema generation has no real user
            return Loan.objects.none()
        return loan_queryset(self.request.user)

    # -- helpers ---------------------------------------------------------------------------------
    def _manager(self) -> bool:
        return self.request.user.has_permission("loans.manage")

    def _require_own_or_manager(self, committee_id: int) -> None:
        if not can_act_for_committee(self.request.user, committee_id, manage="loans.manage"):
            raise PermissionDenied("You can only act for your own committees.")

    def _respond(self, loan: Loan, code: int = status.HTTP_200_OK) -> Response:
        loan = self.get_queryset().get(pk=loan.pk)
        return Response(
            LoanSerializer(loan, context=self.get_serializer_context()).data, status=code
        )

    # -- create / edit ----------------------------------------------------------------------------
    @extend_schema(request=LoanCreateSerializer, responses={201: LoanSerializer})
    def create(self, request, *args, **kwargs):
        body = LoanCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        self._require_own_or_manager(data["committee"].pk)
        if data["issue_now"] and not self._manager():
            raise PermissionDenied(
                "Only the Operations Support Committee can record a loan as handed over."
            )
        loan = services.create_loan(
            user=request.user,
            committee=data["committee"],
            contact_name=data["contact_name"],
            contact_email=data["contact_email"],
            contact_phone=data["contact_phone"],
            purpose=data["purpose"],
            needed_from=data["needed_from"],
            due_date=data["due_date"],
            remarks=data["remarks"],
            lines=data["lines"],
            manager=self._manager(),
            issue_now=data["issue_now"],
            date_out=data.get("date_out"),
        )
        return self._respond(loan, status.HTTP_201_CREATED)

    @extend_schema(request=LoanUpdateSerializer, responses=LoanSerializer)
    def partial_update(self, request, *args, **kwargs):
        loan = self.get_object()
        self._require_own_or_manager(loan.committee_id)
        body = LoanUpdateSerializer(data=request.data, partial=True)
        body.is_valid(raise_exception=True)
        changes = dict(body.validated_data)
        lines = changes.pop("lines", None)
        loan = services.update_loan(
            loan, request.user, changes=changes, lines=lines, manager=self._manager()
        )
        return self._respond(loan)

    # -- decisions --------------------------------------------------------------------------------
    @extend_schema(request=ApproveSerializer, responses=LoanSerializer)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        body = ApproveSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        overrides = {row["line"]: row["qty"] for row in body.validated_data.get("lines", [])}
        loan = services.approve(
            self.get_object(),
            request.user,
            note=body.validated_data["note"],
            qty_overrides=overrides,
        )
        return self._respond(loan)

    @extend_schema(request=ReasonSerializer, responses=LoanSerializer)
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        loan = services.reject(self.get_object(), request.user, note=body.validated_data["note"])
        return self._respond(loan)

    @extend_schema(request=ReasonSerializer, responses=LoanSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        loan = self.get_object()
        self._require_own_or_manager(loan.committee_id)
        body = ReasonSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        loan = services.cancel(
            loan, request.user, note=body.validated_data["note"], by_requester=not self._manager()
        )
        return self._respond(loan)

    # -- hand-over and returns --------------------------------------------------------------------
    @extend_schema(request=IssueSerializer, responses=LoanSerializer)
    @action(detail=True, methods=["post"])
    def issue(self, request, pk=None):
        body = IssueSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        loan = services.issue(
            self.get_object(), request.user, date_out=body.validated_data.get("date_out")
        )
        return self._respond(loan)

    @extend_schema(request=ReturnSerializer, responses=LoanSerializer)
    @action(detail=True, methods=["post"], url_path="returns", url_name="returns")
    def record_return(self, request, pk=None):
        body = ReturnSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        loan = services.record_return(
            self.get_object(), request.user, returns=body.validated_data["returns"]
        )
        return self._respond(loan)
