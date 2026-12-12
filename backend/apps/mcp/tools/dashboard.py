"""The overview: what needs doing in the store room right now."""

from typing import Any

from apps.dashboard.api import DashboardSerializer, dashboard_data
from apps.mcp.registry import ANY, NO_ARGUMENTS, ToolContext, tool


@tool(
    name="get_dashboard_summary",
    title="Get the store-room overview",
    description=(
        "Gives the overview the web app opens on, for you only. loans: requests waiting for a "
        "decision, approved loans still to hand over, loans out, how many are overdue or due back "
        "soon, and the first few overdue and waiting loans. storage: requests waiting, how many "
        "different items and units are stored, how many put-ins are past their removal date, and "
        "the first few waiting requests. inventory: how many items there are and which are running "
        "low (few usable ones left in the room). You see your own committees' loans and storage, "
        "or every committee's if your role allows. A section is null when your role does not allow "
        "you to see that part. Start here to answer 'what needs attention?'."
    ),
    input_schema=NO_ARGUMENTS,
    permissions=ANY,
)
def get_dashboard_summary(ctx: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    return dict(DashboardSerializer(dashboard_data(ctx.actor)).data)
