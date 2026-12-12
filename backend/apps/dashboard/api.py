from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.scope import scope_to_committees
from apps.core.models import SiteSettings
from apps.core.permissions import RolePermission
from apps.loans.api import VIEW_ALL_CODES as LOAN_VIEW_ALL
from apps.loans.api import VIEW_CODES as LOAN_VIEW
from apps.loans.models import Loan
from apps.storage.api import VIEW_ALL_CODES as STORAGE_VIEW_ALL
from apps.storage.api import VIEW_CODES as STORAGE_VIEW
from apps.storage.models import StorageEntry

from . import summary


class LoanBriefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    reference = serializers.CharField()
    committee_name = serializers.CharField()
    status = serializers.CharField()
    due_date = serializers.DateField()
    days_overdue = serializers.IntegerField()


class StorageBriefSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    reference = serializers.CharField()
    committee_name = serializers.CharField()
    direction = serializers.CharField()
    name = serializers.CharField()
    qty = serializers.IntegerField()


class LowStockSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    location_name = serializers.CharField()
    in_room = serializers.IntegerField()


class LoanSummarySerializer(serializers.Serializer):
    waiting = serializers.IntegerField(help_text="Requests waiting for a decision.")
    to_hand_over = serializers.IntegerField(help_text="Approved, not yet handed over.")
    out = serializers.IntegerField(help_text="On loan or partly returned.")
    overdue = serializers.IntegerField()
    due_soon = serializers.IntegerField(help_text="Due back within the due-soon window.")
    overdue_list = LoanBriefSerializer(many=True)
    waiting_list = LoanBriefSerializer(many=True)


class StorageSummarySerializer(serializers.Serializer):
    waiting = serializers.IntegerField()
    stored_items = serializers.IntegerField(help_text="Distinct items stored.")
    stored_qty = serializers.IntegerField(help_text="Total units stored.")
    past_removal = serializers.IntegerField(help_text="Put-ins past their expected removal date.")
    waiting_list = StorageBriefSerializer(many=True)


class InventorySummarySerializer(serializers.Serializer):
    item_count = serializers.IntegerField()
    low_stock_count = serializers.IntegerField()
    low_stock = LowStockSerializer(many=True)


class DashboardSerializer(serializers.Serializer):
    """A section is null when the user has no permission to see that part of the system."""

    loans = LoanSummarySerializer(allow_null=True)
    storage = StorageSummarySerializer(allow_null=True)
    inventory = InventorySummarySerializer(allow_null=True)


def dashboard_data(user) -> dict:
    """The overview `user` may see, ready for `DashboardSerializer`: a section is None when they
    hold no permission for that part of the system. Scoped to their committees unless they can view
    all. Shared by the REST view and the MCP tool; `user` only needs `has_permission`,
    `has_any_permission` and `committee_ids`."""
    site = SiteSettings.load()
    today = timezone.localdate()

    loans = storage = inventory = None
    if user.has_any_permission(*LOAN_VIEW):
        scoped = scope_to_committees(user, Loan.objects.all(), view_all=LOAN_VIEW_ALL)
        loans = summary.loan_summary(scoped, today, site.due_soon_days)
    if user.has_any_permission(*STORAGE_VIEW):
        scoped = scope_to_committees(user, StorageEntry.objects.all(), view_all=STORAGE_VIEW_ALL)
        storage = summary.storage_summary(scoped, today)
    if user.has_permission("inventory.view"):
        inventory = summary.inventory_summary(site.low_stock_threshold)
    return {"loans": loans, "storage": storage, "inventory": inventory}


class DashboardView(APIView):
    """The signed-in user's overview. Scoped to their committees unless they can view all."""

    permission_classes = [RolePermission]
    permission_map = {"get": ()}

    @extend_schema(responses=DashboardSerializer)
    def get(self, request):
        return Response(DashboardSerializer(dashboard_data(request.user)).data)
