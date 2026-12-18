"""MCP stdio client for track_order. Owned by B (B5.1)."""

from typing import Any


def track_order_via_mcp(order_id: str) -> dict[str, Any]:
    raise NotImplementedError("B5.1: implement stdio MCP client in helpdesk/mcp_server/client.py")
