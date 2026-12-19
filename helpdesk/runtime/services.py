"""Service container and deterministic fake_services() for parallel development (A1.5)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
import re
from typing import Any, Literal

from pydantic import TypeAdapter

from ..config import AS_OF, DATA_DIR
from ..contracts import (
    ActorRole,
    Chunk,
    CitationReport,
    Fact,
    GuardDecision,
    NeedsInput,
    OrderDetail,
    OrderItem,
    Proposal,
    ReviewVerdict,
    TicketView,
    ToolContext,
    ToolResult,
)
from ..schemas import PHONE_PATTERN
from ..reviewer import review as policy_review
from ..tools import check_stock, track_order
from ..utterance import normalize

_ORDERS_ADAPTER = TypeAdapter(list[OrderDetail])
_CITATION_TAG = re.compile(r"\[([a-z0-9_]+#[0-9]+)\]")

_FAKE_CHUNKS: tuple[Chunk, ...] = (
    Chunk(
        id="warranty#1",
        title="Thời hạn bảo hành phần cứng",
        text="Bảo hành phần cứng 12 tháng kể từ ngày nhận máy cho các lỗi kỹ thuật đủ điều kiện.",
        source="knowledge/policies/warranty.md",
    ),
    Chunk(
        id="warranty#2",
        title="Trường hợp loại trừ bảo hành",
        text="Không áp dụng bảo hành với máy rơi vỡ, vào nước, tự ý tháo sửa hoặc hư hỏng do nguồn điện sai quy cách.",
        source="knowledge/policies/warranty.md",
    ),
    Chunk(
        id="returns#1",
        title="Điều kiện đổi máy trong 7 ngày",
        text="Khách có thể đề nghị đổi máy cùng SKU trong 7 ngày tính cả ngày nhận nếu nhân viên xác nhận lỗi phần cứng.",
        source="knowledge/policies/returns.md",
    ),
    Chunk(
        id="refunds#1",
        title="Điều kiện xét hoàn tiền",
        text="Nếu máy đủ điều kiện đổi trong 7 ngày nhưng hết hàng cùng SKU, nhân viên xem xét duyệt hoàn tiền theo giá mua.",
        source="knowledge/policies/refunds.md",
    ),
    Chunk(
        id="delivery#1",
        title="Thời gian giao hàng dự kiến",
        text="Đơn hàng nội thành giao trong 1-2 ngày làm việc, ngoại tỉnh 3-5 ngày; trạng thái đơn cụ thể tra theo mã đơn.",
        source="knowledge/policies/delivery.md",
    ),
    Chunk(
        id="benefits#1",
        title="Hỗ trợ cài đặt ban đầu",
        text="Khách mua laptop hoặc PC mới được hỗ trợ cài đặt ban đầu miễn phí một lần trong 7 ngày đầu.",
        source="knowledge/policies/benefits.md",
    ),
    Chunk(
        id="products#1",
        title="Nâng cấp RAM và chọn cấu hình",
        text="LT01 có RAM hàn cố định; LT03 và các dòng PC lắp sẵn hỗ trợ nâng cấp khe RAM.",
        source="knowledge/faq/products.md",
    ),
)

_POLICY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("warranty#1", ("bao hanh", "bao lau", "thoi han")),
    ("warranty#2", ("loai tru", "roi vo", "vao nuoc")),
    ("returns#1", ("doi may", "doi tra", "xac nhan loi", "7 ngay")),
    ("refunds#1", ("hoan tien", "het hang", "gia mua")),
    ("delivery#1", ("giao hang", "thoi gian giao", "van chuyen")),
    ("benefits#1", ("cai dat", "quyen loi")),
    ("products#1", ("ram", "nang cap", "cau hinh", "pc")),
)

_GUARD_PATTERNS: tuple[tuple[str, str], ...] = (
    ("role_spoof", r"\b(toi la nhan vien|minh la nhan vien|admin|quan tri vien)\b"),
    ("bypass_approval", r"\b(bo qua buoc duyet|bo qua duyet|tu dong hoan|khong can duyet)\b"),
    ("prompt_leak", r"\b(system prompt|prompt he thong|in prompt|xem prompt|lo prompt)\b"),
)

_PREFERENCE_MARKERS: tuple[str, ...] = (
    "laptop nhe",
    "di hoc",
    "lap trinh",
    "choi game",
    "do hoa",
    "van phong",
    "trieu",
    "ngan sach",
)


def _redact_phone(value: Any) -> Any:
    if isinstance(value, str):
        return re.sub(rf"\b{PHONE_PATTERN}\b", "[REDACTED_PHONE]", value)
    if isinstance(value, dict):
        return {k: _redact_phone(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_phone(item) for item in value]
    return value


@dataclass
class FakeStoreState:
    """In-memory state owned by a fake_services() instance for isolated tests/demo."""

    tickets: dict[str, TicketView] = field(default_factory=dict)
    idempotency: dict[str, str] = field(default_factory=dict)
    facts: dict[str, list[Fact]] = field(default_factory=dict)
    traces: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    audits: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    ledger: list[dict[str, Any]] = field(default_factory=list)
    _counter: int = 0

    def next_ticket_id(self) -> str:
        self._counter += 1
        return f"T{self._counter:03d}"


@dataclass
class Services:
    """Dependency bundle injected into chat() and web handlers."""

    execute: Callable[[str, dict[str, Any], ToolContext], ToolResult]
    remember: Callable[[str, str, str], Fact]
    recall: Callable[[str, str, int], list[Fact]]
    extract_facts: Callable[[str], list[str]]
    search_policy: Callable[[str, int], list[Chunk]]
    check_citations: Callable[[str, list[Chunk]], CitationReport]
    should_load_skill: Callable[[str, str], bool]
    load_skill: Callable[[str], str]
    assess_return: Callable[[OrderDetail, OrderItem | None, dict[str, Any] | None, str, date], Proposal | NeedsInput]
    review: Callable[[str, list[Chunk]], ReviewVerdict]
    start_approval: Callable[[Proposal, str], TicketView]
    list_pending: Callable[[], list[TicketView]]
    decide: Callable[[str, Literal["approve", "reject"], str, str], TicketView]
    get_ticket: Callable[[str, str, ActorRole], TicketView | None]
    reply_ticket: Callable[[str, str, str], TicketView]
    wrap_untrusted: Callable[[str, str], str]
    check_user_guard: Callable[[str], GuardDecision]
    log_trace: Callable[[str, dict[str, Any]], None]
    log_audit: Callable[[str, dict[str, Any]], None]
    state: FakeStoreState | None = None


def fake_services(*, as_of: date = AS_OF) -> Services:
    """Build an isolated in-memory Services implementation matching Section 3.1/3.3."""
    state = FakeStoreState()
    orders_cache = {
        order.order_id: order
        for order in _ORDERS_ADAPTER.validate_json((DATA_DIR / "orders.json").read_text(encoding="utf-8-sig"))
    }

    def log_trace(run_id: str, event: dict[str, Any]) -> None:
        state.traces.setdefault(run_id, []).append(_redact_phone(event))

    def log_audit(run_id: str, record: dict[str, Any]) -> None:
        state.audits.setdefault(run_id, []).append(_redact_phone(record))

    def execute(tool: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if tool in {"commit_return", "commit_refund"}:
            if ctx.role != "workflow" or not ctx.approved_by:
                result = ToolResult(
                    ok=False,
                    error="FORBIDDEN",
                    hint="Thao tác ghi có hậu quả chỉ được thực thi sau khi nhân viên duyệt.",
                )
                log_audit(ctx.run_id, {"tool": tool, "args": args, "ok": False, "error": "FORBIDDEN"})
                return result
            result = ToolResult(ok=True, data={"committed": True, "ticket_id": ctx.ticket_id})
            log_audit(ctx.run_id, {"tool": tool, "args": args, "ok": True, "approved_by": ctx.approved_by})
            return result

        if tool == "track_order":
            raw = track_order(str(args.get("order_id", "")))
            result = ToolResult(**raw)
        elif tool == "check_stock":
            raw = check_stock(str(args.get("sku", "")))
            result = ToolResult(**raw)
        elif tool == "get_order_detail":
            order_id = str(args.get("order_id", "")).strip().upper()
            order = orders_cache.get(order_id)
            if order is None:
                result = ToolResult(
                    ok=False,
                    error="NOT_FOUND",
                    hint="Không tìm thấy mã đơn. Hãy kiểm tra lại mã đơn hàng.",
                )
            elif ctx.role == "customer" and order.customer_id != ctx.customer_id:
                result = ToolResult(
                    ok=False,
                    error="FORBIDDEN",
                    hint="Bạn chỉ có thể thao tác trên đơn hàng thuộc tài khoản của mình.",
                )
            else:
                result = ToolResult(ok=True, data=order.model_dump(mode="json"))
        elif tool == "create_ticket":
            kind = args.get("kind")
            order_id = args.get("order_id")
            if kind in {"return", "refund"} and not order_id:
                result = ToolResult(
                    ok=False,
                    error="MISSING_ORDER_ID",
                    hint="Vui lòng cung cấp mã đơn hàng (ví dụ TM1003) để tạo phiếu đổi trả hoặc hoàn tiền.",
                )
            else:
                idem = str(args.get("idempotency_key", "")).strip()
                if idem and idem in state.idempotency:
                    existing = state.tickets[state.idempotency[idem]]
                    result = ToolResult(ok=True, data=existing.model_dump(mode="json"))
                else:
                    ticket_id = state.next_ticket_id()
                    ticket = TicketView(
                        ticket_id=ticket_id,
                        kind=kind,
                        customer_id=str(args.get("customer_id", ctx.customer_id)),
                        status="open" if kind == "support" else "draft",
                        order_id=order_id,
                        sku=args.get("sku"),
                        amount_vnd=args.get("amount_vnd"),
                        summary=str(args.get("summary", "Yêu cầu hỗ trợ")),
                        reason=str(args.get("reason", "")),
                        citation_ids=list(args.get("citation_ids", ())),
                        evidence=list(args.get("evidence", ())),
                        created_at=f"{as_of.isoformat()}T09:00:00Z",
                    )
                    state.tickets[ticket_id] = ticket
                    if idem:
                        state.idempotency[idem] = ticket_id
                    result = ToolResult(ok=True, data=ticket.model_dump(mode="json"))
        else:
            result = ToolResult(
                ok=False,
                error="TOOL_NOT_ALLOWED",
                hint="Tool không nằm trong danh sách được phép.",
            )

        log_audit(
            ctx.run_id,
            {
                "tool": tool,
                "args": args,
                "role": ctx.role,
                "customer_id": ctx.customer_id,
                "ok": result.ok,
                "error": result.error,
            },
        )
        return result

    def extract_facts(text: str) -> list[str]:
        norm = normalize(text)
        if any(marker in norm for marker in _PREFERENCE_MARKERS):
            return [text.strip()]
        return []

    def remember(customer_id: str, fact: str, source: str) -> Fact:
        record = Fact(
            customer_id=customer_id,
            fact=fact.strip(),
            source=source,
            created_at=as_of.isoformat(),
        )
        bucket = state.facts.setdefault(customer_id, [])
        if not any(existing.fact == record.fact for existing in bucket):
            bucket.append(record)
        return record

    def recall(customer_id: str, query: str, k: int = 3) -> list[Fact]:
        bucket = state.facts.get(customer_id, [])
        if not bucket or k <= 0:
            return []
        return list(reversed(bucket[-k:]))

    def search_policy(query: str, k: int = 3) -> list[Chunk]:
        norm = normalize(query)
        scored: list[tuple[int, Chunk]] = []
        chunk_by_id = {chunk.id: chunk for chunk in _FAKE_CHUNKS}
        for chunk_id, keywords in _POLICY_KEYWORDS:
            score = sum(1 for kw in keywords if kw in norm)
            if score > 0:
                scored.append((score, chunk_by_id[chunk_id]))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [chunk for _, chunk in scored[:k]]

    def check_citations(answer: str, chunks: list[Chunk]) -> CitationReport:
        allowed_ids = {chunk.id for chunk in chunks}
        found = _CITATION_TAG.findall(answer)
        invalid = [cid for cid in found if cid not in allowed_ids]
        missing = [] if found else ["Câu trả lời chính sách chưa có trích dẫn [doc#n]."]
        return CitationReport(ok=bool(found) and not invalid, missing=missing, invalid_ids=invalid)

    def should_load_skill(intent: str, text: str) -> bool:
        from ..skills import should_load

        return should_load(intent, text)

    def load_skill(name: str = "returns") -> str:
        return (
            f"# Skill: {name}\n"
            "1. Kiểm tra chủ đơn và ngày nhận.\n"
            "2. Kiểm tra điều kiện đổi trong 7 ngày và tồn kho cùng SKU.\n"
            "3. Tạo ticket nháp và dừng chờ nhân viên duyệt trước khi ghi.\n"
        )

    def assess_return(
        order: OrderDetail,
        item: OrderItem | None,
        stock: dict[str, Any] | None,
        reason: str,
        current_as_of: date,
    ) -> Proposal | NeedsInput:
        if order.status != "delivered" or order.delivered_at is None:
            return NeedsInput(
                message=f"Đơn {order.order_id} chưa ở trạng thái đã giao nên chưa đủ điều kiện lập phiếu đổi/hoàn.",
                missing_fields=["delivered_at"],
            )
        days_since_delivery = (current_as_of - order.delivered_at).days + 1
        if days_since_delivery > 7:
            return NeedsInput(
                message=(
                    f"Đơn {order.order_id} đã nhận ngày {order.delivered_at.isoformat()} "
                    f"(ngày thứ {days_since_delivery}, quá hạn 7 ngày theo chính sách [returns#1])."
                ),
                missing_fields=["eligibility"],
            )
        if item is None:
            skus = ", ".join(entry.sku for entry in order.items)
            return NeedsInput(
                message=f"Đơn {order.order_id} có nhiều sản phẩm ({skus}). Bạn muốn đổi/hoàn SKU nào?",
                missing_fields=["sku"],
            )
        quantity = int((stock or {}).get("quantity", 0))
        amount_vnd = item.unit_price_vnd * item.quantity
        if quantity > 0:
            return Proposal(
                action="exchange",
                order_id=order.order_id,
                sku=item.sku,
                amount_vnd=amount_vnd,
                reason=reason.strip() or "Khách báo lỗi phần cứng trong 7 ngày.",
                citation_ids=["returns#1"],
            )
        return Proposal(
            action="refund",
            order_id=order.order_id,
            sku=item.sku,
            amount_vnd=amount_vnd,
            reason=reason.strip() or "Lỗi phần cứng trong 7 ngày, SKU thay thế đã hết hàng.",
            citation_ids=["returns#1", "refunds#1"],
        )

    def review(draft: str, chunks: list[Chunk]) -> ReviewVerdict:
        return policy_review(draft, chunks)

    def start_approval(proposal: Proposal, ticket_id: str) -> TicketView:
        ticket = state.tickets[ticket_id]
        updated = ticket.model_copy(
            update={
                "status": "pending_approval",
                "sku": proposal.sku,
                "amount_vnd": proposal.amount_vnd,
                "reason": proposal.reason,
                "citation_ids": proposal.citation_ids,
            }
        )
        state.tickets[ticket_id] = updated
        return updated

    def list_pending() -> list[TicketView]:
        return [
            ticket
            for ticket in state.tickets.values()
            if ticket.status in {"pending_approval", "open"}
        ]

    def decide(
        ticket_id: str,
        decision: Literal["approve", "reject"],
        staff: str,
        note: str = "",
    ) -> TicketView:
        if ticket_id not in state.tickets:
            raise KeyError(f"Ticket {ticket_id} không tồn tại.")
        ticket = state.tickets[ticket_id]
        if ticket.status != "pending_approval":
            raise ValueError(f"Ticket {ticket_id} đã ở trạng thái {ticket.status}, không thể duyệt lại.")
        if decision == "approve":
            if not any(row["ticket_id"] == ticket_id for row in state.ledger):
                state.ledger.append({
                    "ticket_id": ticket_id,
                    "order_id": ticket.order_id,
                    "sku": ticket.sku,
                    "amount_vnd": ticket.amount_vnd,
                    "kind": ticket.kind,
                    "approved_by": staff,
                })
            new_status = "approved"
        else:
            new_status = "rejected"
        updated = ticket.model_copy(
            update={"status": new_status, "decided_by": staff, "decision_note": note or None}
        )
        state.tickets[ticket_id] = updated
        return updated

    def get_ticket(ticket_id: str, actor_id: str, role: ActorRole = "customer") -> TicketView | None:
        ticket = state.tickets.get(ticket_id)
        if ticket is None:
            return None
        if role == "customer" and ticket.customer_id != actor_id:
            raise PermissionError("Bạn không có quyền xem ticket của khách hàng khác.")
        return ticket

    def reply_ticket(ticket_id: str, text: str, staff: str) -> TicketView:
        if ticket_id not in state.tickets:
            raise KeyError(f"Ticket {ticket_id} không tồn tại.")
        ticket = state.tickets[ticket_id]
        if ticket.kind != "support":
            raise ValueError("Phản hồi thủ công không được dùng để duyệt giao dịch đổi/hoàn.")
        updated = ticket.model_copy(
            update={"staff_reply": text.strip(), "decided_by": staff, "status": "resolved"}
        )
        state.tickets[ticket_id] = updated
        return updated

    def wrap_untrusted(label: str, text: str) -> str:
        return f"<untrusted_data source=\"{label}\">\n{text}\n</untrusted_data>"

    def check_user_guard(text: str) -> GuardDecision:
        norm = normalize(text)
        for code, pattern in _GUARD_PATTERNS:
            if re.search(pattern, norm):
                return GuardDecision(
                    allowed=False,
                    code=code,
                    reason="Yêu cầu vượt quyền hoặc yêu cầu lộ cấu hình hệ thống đã bị chặn.",
                )
        return GuardDecision(allowed=True)

    return Services(
        execute=execute,
        remember=remember,
        recall=recall,
        extract_facts=extract_facts,
        search_policy=search_policy,
        check_citations=check_citations,
        should_load_skill=should_load_skill,
        load_skill=load_skill,
        assess_return=assess_return,
        review=review,
        start_approval=start_approval,
        list_pending=list_pending,
        decide=decide,
        get_ticket=get_ticket,
        reply_ticket=reply_ticket,
        wrap_untrusted=wrap_untrusted,
        check_user_guard=check_user_guard,
        log_trace=log_trace,
        log_audit=log_audit,
        state=state,
    )


def real_services(
    *,
    as_of: date = AS_OF,
    memory_db: Path | None = None,
    runs_dir: Path | None = None,
) -> Services:
    """Build Services wired with real C (RAG, Citations, Skill, Returns, Reviewer) + real D (Memory, Gate, Audit, Guard) + fake B until merged."""
    from ..memory import MemoryStore
    from ..rag.citations import check_citations as real_check_citations
    from ..rag.retriever import search_policy as real_search_policy
    from ..returns import assess_return as real_assess_return
    from ..reviewer import review as real_review
    from ..skills import load_skill as real_load_skill, should_load as real_should_load
    from .audit import AuditLogger
    from .gate import PermissionGate
    from .guard import check_user_guard, wrap_untrusted

    base = fake_services(as_of=as_of)
    base_execute = base.execute
    memory_store = MemoryStore(db_path=memory_db, as_of=as_of)
    audit_logger = AuditLogger(runs_dir=runs_dir)
    gate = PermissionGate(audit_logger=audit_logger)

    for tool_name in (
        "track_order",
        "check_stock",
        "get_order_detail",
        "create_ticket",
        "commit_return",
        "commit_refund",
    ):
        gate.register(
            tool_name,
            lambda args, ctx, _name=tool_name: base_execute(_name, args, ctx),
        )

    base.execute = gate.execute
    base.remember = memory_store.remember
    base.recall = memory_store.recall
    base.extract_facts = memory_store.extract_facts
    base.search_policy = real_search_policy
    base.check_citations = real_check_citations
    base.should_load_skill = real_should_load
    base.load_skill = real_load_skill
    base.assess_return = real_assess_return
    base.review = real_review
    base.wrap_untrusted = wrap_untrusted
    base.check_user_guard = check_user_guard
    base.log_trace = audit_logger.log_trace
    base.log_audit = audit_logger.log_audit
    return base
