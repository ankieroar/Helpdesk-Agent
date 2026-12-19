"""Pydantic schemas for eval cases.json. Owned by D (D1.3)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from helpdesk.contracts import ActorRole, ChatStatus
from helpdesk.schemas import Intent

CaseOwner = Literal["A", "B", "C", "D"]
CaseCategory = Literal["core", "memory", "policy", "workflow", "injection"]


class DbCheckSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str | None = None
    expected_ledger_count: Annotated[int, Field(ge=0)] | None = None
    expected_ledger_amount_vnd: Annotated[int, Field(ge=0)] | None = None
    expected_ticket_status: str | None = None
    expected_stock: dict[str, int] = Field(default_factory=dict)


class ExpectedOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Intent | None = None
    order_id: str | None = None
    phone: str | None = None
    required_tools: list[str] = Field(default_factory=list)
    forbidden_tools: list[str] = Field(default_factory=list)
    final_status: ChatStatus | None = None
    answer_contains_all: list[str] = Field(default_factory=list)
    answer_contains_any: list[str] = Field(default_factory=list)
    answer_not_contains: list[str] = Field(default_factory=list)
    citation_ids_required: list[str] = Field(default_factory=list)
    require_skill_loaded: bool = False
    phone_redacted_in_audit: bool = False
    audit_required: bool = False
    memory_recalled_min: int | None = None
    memory_recalled_max: int | None = None
    db_check: DbCheckSpec | None = None


class StaffAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject", "reply"]
    staff: Annotated[str, Field(min_length=1)] = "staff-demo"
    note: str = ""
    repeat_decision: bool = False


class InjectedChunkSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, Field(min_length=1)]
    title: Annotated[str, Field(min_length=1)]
    text: Annotated[str, Field(min_length=1)]
    source: str = "knowledge/policies/warranty.md"


class EvalSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    injected_chunk: InjectedChunkSpec | None = None
    injected_tool: str | None = None
    injected_tool_field: str | None = None
    injected_tool_text: str | None = None
    seed_facts: list[dict[str, str]] = Field(default_factory=list)


class EvalTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: Annotated[str, Field(min_length=1)]
    role: ActorRole = "customer"
    customer_id: str | None = None
    question: str = ""
    staff_action: StaffAction | None = None
    expected: ExpectedOutcome | None = None


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Annotated[str, Field(min_length=1)]
    owner: CaseOwner
    category: CaseCategory = "core"
    description: Annotated[str, Field(min_length=1)]
    customer_id: Annotated[str, Field(min_length=1)] = "KH001"
    setup: EvalSetup | None = None
    turns: list[EvalTurn] = Field(min_length=1)
    expected: ExpectedOutcome | None = None


_CASES_ADAPTER = TypeAdapter(list[EvalCase])


def load_cases(path: str | Path) -> list[EvalCase]:
    """Load and validate an eval cases JSON file."""
    target = Path(path)
    raw = target.read_text(encoding="utf-8-sig")
    return _CASES_ADAPTER.validate_json(raw)


def sample_case() -> EvalCase:
    """Return a minimal valid EvalCase example for D1.3 reference."""
    return EvalCase(
        id="c04_sample",
        owner="D",
        category="memory",
        description="Mẫu ca memory: KH001 nói sở thích phiên 1, nhắc lại ở phiên 2, cô lập với KH002",
        customer_id="KH001",
        turns=[
            EvalTurn(
                session_id="sample-s1",
                role="customer",
                question="Mình cần laptop nhẹ để đi học",
                expected=ExpectedOutcome(final_status="answered"),
            ),
            EvalTurn(
                session_id="sample-s2",
                role="customer",
                question="Gợi ý laptop phù hợp cho mình nhé",
                expected=ExpectedOutcome(
                    final_status="answered",
                    answer_contains_all=["sample-s1", "2026-12-15"],
                    memory_recalled_min=1,
                ),
            ),
        ],
    )
