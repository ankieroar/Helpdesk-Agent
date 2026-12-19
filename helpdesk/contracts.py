"""Shared Pydantic contracts exchanged across A, B, C, and D modules.

Only A modifies this file. Any schema update must keep fixture compatibility tests green.
"""

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .schemas import Intent, IntentResult
from .utterance import LookupIntent

Mode = Literal["offline", "real"]
PromptVariant = Literal["baseline", "after"]
ActorRole = Literal["customer", "staff", "workflow"]
TicketKind = Literal["return", "refund", "support"]
TicketStatus = Literal[
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "needs_review",
    "open",
    "resolved",
]
ChatStatus = Literal[
    "answered",
    "needs_input",
    "pending_approval",
    "handoff",
    "blocked",
    "not_found",
    "invalid_code",
    "tools_disabled",
    "schema_error",
    "loop_detected",
    "budget_exhausted",
    "invalid_action",
    "tool_error",
    "model_error",
]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    customer_id: Annotated[str, Field(min_length=1, max_length=32)] = "KH001"
    session_id: Annotated[str, Field(min_length=1, max_length=64)] = "default"
    question: Annotated[str, Field(min_length=1, max_length=2000)]
    mode: Mode = "offline"
    variant: PromptVariant = "baseline"
    use_tools: bool = True
    pending_lookup: LookupIntent | None = None


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Annotated[str, Field(min_length=1)]
    title: Annotated[str, Field(min_length=1)]
    excerpt: Annotated[str, Field(min_length=1)]


class ChatResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: Annotated[str, Field(min_length=1)]
    status: ChatStatus
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    ticket_id: str | None = None
    stop_reason: str
    steps: int = 0
    intent: IntentResult | None = None
    trace: list[dict[str, Any]] = Field(default_factory=list)
    pending_lookup: LookupIntent | None = None


class ToolContext(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: Annotated[str, Field(min_length=1)]
    customer_id: Annotated[str, Field(min_length=1)]
    session_id: Annotated[str, Field(min_length=1)]
    role: ActorRole = "customer"
    intent: Intent | None = None
    approved_by: str | None = None
    ticket_id: str | None = None


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None
    hint: str | None = None


class Chunk(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: Annotated[str, Field(min_length=1)]
    title: Annotated[str, Field(min_length=1)]
    text: Annotated[str, Field(min_length=1)]
    source: str = ""


class CitationReport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    ok: bool
    missing: list[str] = Field(default_factory=list)
    invalid_ids: list[str] = Field(default_factory=list)


class OrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    sku: Annotated[str, Field(min_length=1)]
    quantity: Annotated[int, Field(ge=1)]
    unit_price_vnd: Annotated[int, Field(ge=0)]


class OrderDetail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: Annotated[str, Field(min_length=1)]
    customer_id: Annotated[str, Field(min_length=1)]
    status: Literal["processing", "in_transit", "delivered", "cancelled"]
    estimated_delivery: date | None = None
    delivered_at: date | None = None
    items: list[OrderItem] = Field(min_length=1)


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["exchange", "refund"]
    order_id: Annotated[str, Field(min_length=1)]
    sku: Annotated[str, Field(min_length=1)]
    amount_vnd: Annotated[int, Field(ge=0)]
    reason: Annotated[str, Field(min_length=1)]
    citation_ids: list[str] = Field(default_factory=list)


class NeedsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    message: Annotated[str, Field(min_length=1)]
    missing_fields: list[str] = Field(default_factory=list)


class TicketView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: Annotated[str, Field(min_length=1)]
    kind: TicketKind
    customer_id: Annotated[str, Field(min_length=1)]
    status: TicketStatus
    order_id: str | None = None
    sku: str | None = None
    amount_vnd: int | None = None
    summary: Annotated[str, Field(min_length=1)]
    reason: str = ""
    citation_ids: list[str] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    staff_reply: str | None = None
    decided_by: str | None = None
    decision_note: str | None = None
    created_at: str = ""


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    customer_id: Annotated[str, Field(min_length=1)]
    fact: Annotated[str, Field(min_length=1)]
    source: Annotated[str, Field(min_length=1)]
    created_at: Annotated[str, Field(min_length=1)]


class ReviewVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    verdict: Literal["pass", "handoff"]
    reason: str = ""


class GuardDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    allowed: bool
    reason: str = ""
    code: str = ""
