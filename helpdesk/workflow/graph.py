"""LangGraph human-in-the-loop (HITL) approval workflow for SAL (B3.1).

Flow:
    validate -> persist_ticket -> approval (interrupt)
        |-- reject / invalid --> save_decision -> END
        |-- approve --> recheck
                            |-- failed (data changed) --> save_decision (needs_review) -> END
                            |-- ok --> commit (via injected execute gate) -> read_back -> END

Key safety properties:
- The ticket is persisted BEFORE interrupt() so resuming cannot create duplicate tickets.
- recheck re-reads canonical order, price, stock, and ticket status from SQLite.
- commit is injected as a callback that must enforce D's execute() gate with approved_by;
  no commit_return / commit_refund tool is exposed to the chat model.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Callable, TypedDict


class WorkflowState(TypedDict, total=False):
    proposal: dict[str, Any]
    ticket_id: str
    decision: str
    staff: str
    note: str
    recheck_result: dict[str, Any]
    result: dict[str, Any]
    ticket: dict[str, Any]
    status: str
    error: str


def _validate_proposal(proposal: dict[str, Any]) -> str | None:
    if not isinstance(proposal, dict):
        return "INVALID_PROPOSAL: proposal phải là dict."
    required = {"action", "order_id", "sku", "amount_vnd", "reason", "citation_ids"}
    missing = sorted(required - set(proposal))
    if missing:
        return f"INVALID_PROPOSAL: thiếu {missing}"
    if proposal["action"] not in {"exchange", "refund"}:
        return "INVALID_PROPOSAL: action phải là exchange hoặc refund"
    amount = proposal["amount_vnd"]
    if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
        return "INVALID_PROPOSAL: amount_vnd phải là số nguyên không âm"
    return None


def build_graph(
    *,
    create_or_get_ticket: Callable[..., str],
    load_ticket: Callable[[str], dict[str, Any] | None],
    recheck: Callable[[dict[str, Any] | None, dict[str, Any]], dict[str, Any]],
    commit: Callable[[str, dict[str, Any], str, str], dict[str, Any]],
    save_decision: Callable[[str, str, str, str | None], Any],
    checkpointer: Any = None,
) -> Any:
    """Build and compile the HITL approval StateGraph."""
    try:
        from langgraph.graph import END, StateGraph
        from langgraph.types import interrupt
    except ImportError as exc:
        raise RuntimeError("Cần cài langgraph để chạy workflow HITL.") from exc

    def validate(state: WorkflowState) -> dict[str, Any]:
        error = _validate_proposal(state.get("proposal", {}))
        if error:
            return {"error": error, "status": "needs_review"}
        return {}

    def persist_ticket(state: WorkflowState) -> dict[str, Any]:
        # Must run BEFORE interrupt() because resuming replays the interrupted node.
        requested_tid = state.get("ticket_id")
        tid = create_or_get_ticket(state["proposal"], ticket_id=requested_tid)
        return {"ticket_id": tid, "status": "pending_approval"}

    def approval(state: WorkflowState) -> dict[str, Any]:
        payload = interrupt(
            {
                "type": "approval_required",
                "ticket_id": state["ticket_id"],
                "proposal": state["proposal"],
            }
        )
        if not isinstance(payload, dict):
            return {"decision": "reject", "staff": "unknown", "note": "INVALID_RESUME_PAYLOAD"}
        return {
            "decision": str(payload.get("decision", "reject")),
            "staff": str(payload.get("staff", "unknown")),
            "note": str(payload.get("note", "")),
        }

    def route_after_validate(state: WorkflowState) -> str:
        if state.get("error"):
            return "save_decision" if state.get("ticket_id") else END
        return "persist_ticket"

    def route_after_approval(state: WorkflowState) -> str:
        return "recheck" if state.get("decision") == "approve" else "save_decision"

    def recheck_node(state: WorkflowState) -> dict[str, Any]:
        ticket = load_ticket(state["ticket_id"])
        check = recheck(ticket, state["proposal"])
        if not check.get("ok"):
            err = str(check.get("error", "NEEDS_REVIEW"))
            return {"error": err, "recheck_result": check, "status": "needs_review"}
        return {"recheck_result": check, "error": ""}

    def route_after_recheck(state: WorkflowState) -> str:
        return "commit" if not state.get("error") else "save_decision"

    def commit_node(state: WorkflowState) -> dict[str, Any]:
        # commit callback MUST invoke D's execute() gate with approved_by & role="workflow".
        res = commit(
            state["ticket_id"],
            state["proposal"],
            state.get("staff", "unknown"),
            state.get("note", ""),
        )
        if not res.get("ok"):
            return {"error": str(res.get("error", "COMMIT_FAILED")), "result": res, "status": "needs_review"}
        return {"result": res, "status": "approved"}

    def read_back_node(state: WorkflowState) -> dict[str, Any]:
        ticket = load_ticket(state["ticket_id"])
        return {"ticket": ticket or {}, "status": (ticket or {}).get("status", state.get("status", "approved"))}

    def save_node(state: WorkflowState) -> dict[str, Any]:
        if state.get("error"):
            target_status = "needs_review"
            note = state.get("error")
        elif state.get("decision") == "reject":
            target_status = "rejected"
            note = state.get("note") or None
        else:
            target_status = "needs_review"
            note = state.get("note") or None

        save_decision(
            state["ticket_id"],
            target_status,
            state.get("staff", "system"),
            note,
        )
        ticket = load_ticket(state["ticket_id"])
        return {
            "status": target_status,
            "ticket": ticket or {},
            "result": {"ok": target_status == "rejected", "status": target_status, "error": state.get("error")},
        }

    def route_after_commit(state: WorkflowState) -> str:
        return "read_back" if not state.get("error") else "save_decision"

    graph = StateGraph(WorkflowState)
    graph.add_node("validate", validate)
    graph.add_node("persist_ticket", persist_ticket)
    graph.add_node("approval", approval)
    graph.add_node("recheck", recheck_node)
    graph.add_node("commit", commit_node)
    graph.add_node("read_back", read_back_node)
    graph.add_node("save_decision", save_node)

    graph.set_entry_point("validate")
    graph.add_conditional_edges("validate", route_after_validate)
    graph.add_edge("persist_ticket", "approval")
    graph.add_conditional_edges("approval", route_after_approval)
    graph.add_conditional_edges("recheck", route_after_recheck)
    graph.add_conditional_edges("commit", route_after_commit)
    graph.add_edge("read_back", END)
    graph.add_edge("save_decision", END)

    return graph.compile(checkpointer=checkpointer)


def build_approval_graph(checkpointer: Any, **callbacks: Callable[..., Any]) -> Any:
    """Stub-compatible wrapper matching helpdesk/workflow/graph.py in the main repo."""
    return build_graph(checkpointer=checkpointer, **callbacks)


def make_sqlite_checkpointer(db_path: str | Path) -> Any:
    """Create a persistent SqliteSaver checkpointer backed by SQLite."""
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:
        raise RuntimeError(
            "Cần cài langgraph-checkpoint-sqlite (có trong requirements.txt) để dùng SqliteSaver."
        ) from exc

    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    saver = SqliteSaver(conn)
    if hasattr(saver, "setup"):
        saver.setup()
    return saver


__all__ = [
    "WorkflowState",
    "build_approval_graph",
    "build_graph",
    "make_sqlite_checkpointer",
]
