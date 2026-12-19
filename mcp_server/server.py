"""FastMCP stdio server exposing read-only track_order (B5.1)."""

from __future__ import annotations

import os

from helpdesk.tools import track_order as _track_order_tool


def create_server():
    """Build a FastMCP server exposing the public track_order lookup tool."""
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise RuntimeError(
            "Cần cài package mcp (có trong requirements.txt) để chạy FastMCP server."
        ) from exc

    mcp = FastMCP("sal-order-tools")
    db_override = os.getenv("HELPDESK_DB") or None

    @mcp.tool()
    def track_order(order_id: str) -> dict:
        """Tra trạng thái công khai và ngày giao dự kiến của đơn hàng (ví dụ TM1001)."""
        return _track_order_tool(order_id, db_path=db_override)

    return mcp


def run_server() -> None:
    """Start the MCP server on stdio transport."""
    create_server().run(transport="stdio")


if __name__ == "__main__":
    run_server()
