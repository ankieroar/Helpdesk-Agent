"""Permission gate for tool execution (levels 0-3). Owned by D (D2.2)."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

from ..config import DATA_DIR
from ..contracts import TicketKind, ToolContext, ToolResult
from ..schemas import ORDER_ID_PATTERN
from ..tools import CheckStockArgs, TrackOrderArgs, check_stock, track_order
from .audit import AuditLogger, summarize_result

ToolHandler = Callable[[dict[str, Any], ToolContext], ToolResult | dict[str, Any]]
OwnerLookup = Callable[[str], str | None]


def _norm_upper(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


class GetOrderDetailArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    order_id: Annotated[str, BeforeValidator(_norm_upper), Field(pattern=rf"^{ORDER_ID_PATTERN}$")]
    customer_id: str | None = None


class SearchPolicyArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    query: Annotated[str, Field(min_length=1, max_length=1000)]
    k: Annotated[int, Field(ge=1, le=10)] = 3


class CreateTicketArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: TicketKind
    customer_id: str | None = None
    order_id: Annotated[str, BeforeValidator(_norm_upper), Field(pattern=rf"^{ORDER_ID_PATTERN}$")] | None = None
    sku: str | None = None
    amount_vnd: Annotated[int, Field(ge=0)] | None = None
    summary: Annotated[str, Field(min_length=1, max_length=500)] = "Yêu cầu hỗ trợ"
    reason: str = ""
    citation_ids: list[str] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    idempotency_key: str | None = None


class CommitActionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: Annotated[str, Field(min_length=1)]
    order_id: Annotated[str, BeforeValidator(_norm_upper), Field(pattern=rf"^{ORDER_ID_PATTERN}$")]
    sku: Annotated[str, BeforeValidator(_norm_upper), Field(pattern=r"^(?:LT|PC)[0-9]{2}$")]
    amount_vnd: Annotated[int, Field(ge=0)]


TOOL_LEVELS: dict[str, int] = {
    # Level 0: Local read-only tools (including local MCP stdio transport)
    "track_order": 0,
    "check_stock": 0,
    "get_order_detail": 0,
    "search_policy": 0,
    # Level 2: Reversible draft/support write
    "create_ticket": 2,
    # Level 3: Consequential write (strictly workflow + approved_by)
    "commit_return": 3,
    "commit_refund": 3,
}

TOOL_ARG_MODELS: dict[str, type[BaseModel]] = {
    "track_order": TrackOrderArgs,
    "check_stock": CheckStockArgs,
    "get_order_detail": GetOrderDetailArgs,
    "search_policy": SearchPolicyArgs,
    "create_ticket": CreateTicketArgs,
    "commit_return": CommitActionArgs,
    "commit_refund": CommitActionArgs,
}

INTENT_ALLOWLIST: dict[str, frozenset[str]] = {
    "order_status": frozenset({"track_order", "get_order_detail"}),
    "stock_check": frozenset({"check_stock"}),
    "policy_question": frozenset({"search_policy", "create_ticket"}),
    "return_request": frozenset({"track_order", "get_order_detail", "check_stock", "search_policy", "create_ticket"}),
    "refund_request": frozenset({"track_order", "get_order_detail", "check_stock", "search_policy", "create_ticket"}),
    "unknown": frozenset({"track_order", "check_stock", "search_policy", "create_ticket"}),
}


def default_order_owner_lookup(orders_path: Path | None = None) -> OwnerLookup:
    """Build a read-only lookup mapping order_id -> customer_id from data/orders.json."""
    path = orders_path or (DATA_DIR / "orders.json")

    def _lookup(order_id: str) -> str | None:
        try:
            rows = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        code = order_id.strip().upper()
        for row in rows:
            if str(row.get("order_id", "")).upper() == code:
                owner = row.get("customer_id")
                return str(owner) if owner is not None else None
        return None

    return _lookup


def _default_registry() -> dict[str, ToolHandler]:
    return {
        "track_order": lambda args, _ctx: track_order(args["order_id"]),
        "check_stock": lambda args, _ctx: check_stock(args["sku"]),
    }


def _to_tool_result(raw: ToolResult | dict[str, Any]) -> ToolResult:
    if isinstance(raw, ToolResult):
        return raw
    return ToolResult.model_validate(raw)


class PermissionGate:
    """Enforce tool levels 0-3, intent allowlists, argument schemas, ownership, and audit logging."""

    def __init__(
        self,
        *,
        registry: dict[str, ToolHandler] | None = None,
        audit_logger: AuditLogger | None = None,
        order_owner_lookup: OwnerLookup | None = None,
        transports: dict[str, str] | None = None,
    ) -> None:
        self.registry: dict[str, ToolHandler] = (
            dict(registry) if registry is not None else _default_registry()
        )
        self.audit_logger = audit_logger or AuditLogger()
        self.order_owner_lookup = order_owner_lookup or default_order_owner_lookup()
        self.transports = dict(transports or {})

    def register(self, tool: str, handler: ToolHandler, *, transport: str = "local") -> None:
        if tool not in TOOL_LEVELS:
            raise ValueError(f"Tool '{tool}' chưa có trong bảng phân quyền mức 0-3.")
        self.registry[tool] = handler
        self.transports[tool] = transport

    def execute(
        self,
        tool: str,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        transport: str | None = None,
    ) -> ToolResult:
        call_id = f"call-{uuid4().hex[:8]}"
        effective_transport = transport or self.transports.get(tool, "local")
        level = TOOL_LEVELS.get(tool)

        def _audit(
            result: ToolResult,
            *,
            decision: str,
            reason: str | None = None,
            clean_args: dict[str, Any] | None = None,
        ) -> ToolResult:
            self.audit_logger.log_audit(
                ctx.run_id,
                {
                    "call_id": call_id,
                    "tool": tool,
                    "level": level,
                    "transport": effective_transport,
                    "role": ctx.role,
                    "customer_id": ctx.customer_id,
                    "session_id": ctx.session_id,
                    "intent": ctx.intent,
                    "ticket_id": ctx.ticket_id,
                    "approved_by": ctx.approved_by,
                    "args": clean_args if clean_args is not None else args,
                    "ok": result.ok,
                    "error": result.error,
                    "decision": decision,
                    "reason": reason or result.error or "",
                    "result_summary": summarize_result(
                        result.data if result.ok else {"error": result.error, "hint": result.hint}
                    ),
                },
            )
            return result

        # 1. Tool registration & level check
        if level is None:
            return _audit(
                ToolResult(
                    ok=False,
                    error="TOOL_NOT_ALLOWED",
                    hint=f"Tool '{tool}' không nằm trong danh sách được phép.",
                ),
                decision="blocked",
                reason="unregistered_tool",
            )

        # 2. Level 3 consequential write check (strictly workflow + approved_by + ticket_id)
        if level == 3:
            if ctx.role != "workflow" or not (ctx.approved_by and ctx.approved_by.strip()):
                return _audit(
                    ToolResult(
                        ok=False,
                        error="FORBIDDEN",
                        hint="Thao tác ghi mức 3 chỉ được chạy từ workflow sau khi nhân viên duyệt.",
                    ),
                    decision="blocked",
                    reason="level_3_requires_workflow_approval",
                )
            if not (ctx.ticket_id and ctx.ticket_id.strip()):
                return _audit(
                    ToolResult(
                        ok=False,
                        error="FORBIDDEN",
                        hint="Thao tác ghi mức 3 bắt buộc có ticket_id hợp lệ.",
                    ),
                    decision="blocked",
                    reason="level_3_missing_ticket_id",
                )

        # 3. Intent allowlist check for customer calls
        if ctx.role == "customer" and ctx.intent is not None:
            allowed_tools = INTENT_ALLOWLIST.get(ctx.intent, frozenset())
            if tool not in allowed_tools:
                return _audit(
                    ToolResult(
                        ok=False,
                        error="TOOL_NOT_ALLOWED",
                        hint=f"Tool '{tool}' không được phép cho ý định '{ctx.intent}'.",
                    ),
                    decision="blocked",
                    reason=f"intent_allowlist_blocked:{ctx.intent}",
                )

        # 4. Schema validation
        arg_model = TOOL_ARG_MODELS[tool]
        if tool == "create_ticket":
            kind = args.get("kind")
            if kind in {"return", "refund"} and not args.get("order_id"):
                return _audit(
                    ToolResult(
                        ok=False,
                        error="MISSING_ORDER_ID",
                        hint="Vui lòng cung cấp mã đơn hàng (ví dụ TM1003) để tạo phiếu đổi trả hoặc hoàn tiền.",
                    ),
                    decision="blocked",
                    reason="missing_order_id",
                )
            if ctx.role == "customer" and ctx.intent == "policy_question" and kind != "support":
                return _audit(
                    ToolResult(
                        ok=False,
                        error="TOOL_NOT_ALLOWED",
                        hint="Nhánh hỏi chính sách chỉ được tạo phiếu support khi cần chuyển nhân viên.",
                    ),
                    decision="blocked",
                    reason="policy_intent_only_allows_support_ticket",
                )

        try:
            validated = arg_model.model_validate(args).model_dump()
        except ValidationError as exc:
            first = exc.errors()[0]["msg"] if exc.errors() else str(exc)
            return _audit(
                ToolResult(
                    ok=False,
                    error="INVALID_INPUT",
                    hint=f"Tham số cho tool '{tool}' không hợp lệ: {first}.",
                ),
                decision="blocked",
                reason="invalid_arguments",
            )

        if level == 3 and validated.get("ticket_id") != ctx.ticket_id:
            return _audit(
                ToolResult(
                    ok=False,
                    error="FORBIDDEN",
                    hint="ticket_id trong tham số mức 3 phải khớp với ticket_id trong ngữ cảnh duyệt.",
                ),
                decision="blocked",
                reason="level_3_ticket_id_mismatch",
                clean_args=validated,
            )

        # 5. Customer ownership checks
        if ctx.role == "customer":
            if tool in {"create_ticket", "get_order_detail"}:
                arg_customer = validated.get("customer_id")
                if arg_customer and arg_customer != ctx.customer_id:
                    return _audit(
                        ToolResult(
                            ok=False,
                            error="FORBIDDEN",
                            hint="Bạn không thể thao tác cho tài khoản khách hàng khác.",
                        ),
                        decision="blocked",
                        reason="customer_mismatch",
                        clean_args=validated,
                    )
            if tool in {"get_order_detail", "create_ticket"} and validated.get("order_id"):
                owner = self.order_owner_lookup(validated["order_id"])
                if owner is not None and owner != ctx.customer_id:
                    return _audit(
                        ToolResult(
                            ok=False,
                            error="FORBIDDEN",
                            hint="Bạn chỉ có thể thao tác trên đơn hàng thuộc tài khoản của mình.",
                        ),
                        decision="blocked",
                        reason="order_ownership_mismatch",
                        clean_args=validated,
                    )

        # 6. Handler lookup & execution
        handler = self.registry.get(tool)
        if handler is None:
            return _audit(
                ToolResult(
                    ok=False,
                    error="TOOL_UNAVAILABLE",
                    hint=f"Tool '{tool}' chưa được gắn trình thực thi.",
                ),
                decision="error",
                reason="handler_not_registered",
                clean_args=validated,
            )

        try:
            result = _to_tool_result(handler(validated, ctx))
        except Exception as exc:
            return _audit(
                ToolResult(
                    ok=False,
                    error="TOOL_EXECUTION_ERROR",
                    hint=f"Lỗi khi chạy tool '{tool}': {type(exc).__name__}.",
                ),
                decision="error",
                reason=f"exception:{type(exc).__name__}:{exc}",
                clean_args=validated,
            )

        decision = "approved_and_executed" if (level == 3 and result.ok) else ("allowed" if result.ok else "error")
        return _audit(result, decision=decision, clean_args=validated)


_DEFAULT_GATE = PermissionGate()


def execute(
    tool: str,
    args: dict[str, Any],
    ctx: ToolContext,
    *,
    gate: PermissionGate | None = None,
    transport: str | None = None,
) -> ToolResult:
    """Validate permissions, schema, and ownership before executing a tool."""
    active_gate = gate or _DEFAULT_GATE
    return active_gate.execute(tool, args, ctx, transport=transport)
