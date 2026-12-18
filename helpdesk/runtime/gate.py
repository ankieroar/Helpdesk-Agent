"""Permission gate for tool execution (levels 0-3). Owned by D (D2.2)."""

from typing import Any

from ..contracts import ToolContext, ToolResult


def execute(tool: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Validate permissions, schema, and ownership before executing a tool."""
    raise NotImplementedError("D2.2: implement permission gate in helpdesk/runtime/gate.py")
