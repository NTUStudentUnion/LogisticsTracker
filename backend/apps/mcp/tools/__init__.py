"""Every MCP tool. Importing this package registers them (`McpConfig.ready` does it once).

One module per area, each registering its tools with `@tool(...)` from `apps.mcp.registry`. To
add a tool, put it in the module for its area (or a new one imported below) and see "How to add an
MCP tool" in backend/apps/mcp/AGENTS.md.
"""

from . import catalog, dashboard, identity, inventory, loans, storage  # noqa: F401
