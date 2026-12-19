"""MCP stdio client for track_order (B5.1).

Strictly NO silent fallback to local Python tool functions. If the MCP server
is unavailable, disconnected, or returns an error, callers receive a clear
MCP_UNAVAILABLE failure.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import json
import os
import sys
from typing import Any


def _extract_tool_payload(call_result: Any) -> dict[str, Any]:
    if isinstance(call_result, dict):
        return call_result

    structured = getattr(call_result, "structuredContent", None)
    if isinstance(structured, dict):
        if "result" in structured and isinstance(structured["result"], dict):
            return structured["result"]
        return structured

    content = getattr(call_result, "content", None) or []
    for block in content:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed

    raise RuntimeError("MCP_UNAVAILABLE: Không giải mã được phản hồi JSON từ MCP server.")


class MCPOrderClient:
    """Async stdio client connecting to helpdesk.mcp_server.server."""

    def __init__(
        self,
        command: str | None = None,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
    ):
        self.command = command or os.getenv("MCP_SERVER_COMMAND", sys.executable)
        self.args = args if args is not None else ["-m", "helpdesk.mcp_server.server"]
        self.env = env
        self._stack: AsyncExitStack | None = None
        self._session: Any = None

    async def connect(self) -> MCPOrderClient:
        try:
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client

            self._stack = AsyncExitStack()
            params = StdioServerParameters(command=self.command, args=self.args, env=self.env)
            read, write = await self._stack.enter_async_context(stdio_client(params))
            self._session = await self._stack.enter_async_context(ClientSession(read, write))
            await self._session.initialize()
        except Exception as exc:
            await self.close()
            raise RuntimeError(f"MCP_UNAVAILABLE: Không kết nối được MCP server ({exc}).") from exc
        return self

    async def track_order(self, order_id: str) -> dict[str, Any]:
        if self._session is None:
            raise RuntimeError("MCP_UNAVAILABLE: Client chưa kết nối MCP server.")
        try:
            result = await self._session.call_tool("track_order", {"order_id": order_id})
            if getattr(result, "isError", False):
                raise RuntimeError("MCP_UNAVAILABLE: Tool MCP trả lỗi thực thi.")
            payload = _extract_tool_payload(result)
            payload.setdefault("transport", "mcp")
            return payload
        except RuntimeError as exc:
            if "MCP_UNAVAILABLE" in str(exc):
                raise
            raise RuntimeError(f"MCP_UNAVAILABLE: Gọi tool qua MCP thất bại ({exc}).") from exc
        except Exception as exc:
            raise RuntimeError(f"MCP_UNAVAILABLE: Gọi tool qua MCP thất bại ({exc}).") from exc

    async def close(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            finally:
                self._stack = None
                self._session = None


async def _call_once(
    order_id: str,
    *,
    command: str | None = None,
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    client = await MCPOrderClient(command=command, args=args, env=env).connect()
    try:
        return await client.track_order(order_id)
    finally:
        await client.close()


def track_order_via_mcp(
    order_id: str,
    *,
    command: str | None = None,
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Synchronous wrapper for Agent/services.py; never falls back to local tool."""
    try:
        return asyncio.run(_call_once(order_id, command=command, args=args, env=env))
    except RuntimeError as exc:
        msg = str(exc)
        if "MCP_UNAVAILABLE" not in msg:
            msg = f"MCP_UNAVAILABLE: {msg}"
        return {
            "ok": False,
            "error": "MCP_UNAVAILABLE",
            "hint": "Không kết nối được MCP server. Hãy kiểm tra tiến trình helpdesk.mcp_server.server.",
            "detail": msg,
            "transport": "mcp",
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": "MCP_UNAVAILABLE",
            "hint": "Không kết nối được MCP server. Hãy kiểm tra tiến trình helpdesk.mcp_server.server.",
            "detail": str(exc),
            "transport": "mcp",
        }


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Gọi track_order qua MCP stdio server")
    parser.add_argument("order_id", default="TM1001", nargs="?")
    args = parser.parse_args()
    result = track_order_via_mcp(args.order_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
