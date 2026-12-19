"""Approval workflow service facade around LangGraph HITL graph (B3.2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Literal
import uuid

from ..store import DEFAULT_DB_PATH, SQLiteTicketStore
from .graph import build_graph, make_sqlite_checkpointer


def _to_plain_dict(obj: Any) -> dict[str, Any]:
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return dict(obj)


class WorkflowService:
    """High-level API used by Agent, Web staff console, and fallback CLI."""

    def __init__(self, graph: Any, ticket_store: SQLiteTicketStore, *, checkpointer: Any = None):
        self.graph = graph
        self.ticket_store = ticket_store
        self._checkpointer = checkpointer

    def close(self) -> None:
        """Close the underlying SQLite checkpointer connection if owned (Windows cleanup)."""
        conn = getattr(self._checkpointer, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def start(
        self,
        proposal: Any,
        ticket_id: str | None = None,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Start approval workflow; creates/updates ticket and pauses at interrupt()."""
        prop_dict = _to_plain_dict(proposal)
        tid = thread_id or str(uuid.uuid4())
        config = {"configurable": {"thread_id": tid}}

        initial_state: dict[str, Any] = {"proposal": prop_dict}
        if ticket_id:
            initial_state["ticket_id"] = ticket_id

        result = self.graph.invoke(initial_state, config=config)
        persisted_ticket_id = result.get("ticket_id") or ticket_id
        if persisted_ticket_id:
            self.ticket_store.bind_thread(persisted_ticket_id, tid)
            ticket = self.ticket_store.get_ticket_raw(persisted_ticket_id) or {}
            return {
                "ok": not bool(result.get("error")),
                "thread_id": tid,
                "ticket_id": persisted_ticket_id,
                "status": ticket.get("status", result.get("status", "pending_approval")),
                "ticket": ticket,
                "interrupted": "__interrupt__" in result,
                "error": result.get("error"),
            }
        return {
            "ok": False,
            "thread_id": tid,
            "status": result.get("status", "needs_review"),
            "error": result.get("error", "INVALID_PROPOSAL"),
        }

    def list_pending(self) -> list[dict[str, Any]]:
        """List tickets awaiting approval, support triage, or re-review."""
        return self.ticket_store.list_pending()

    def decide(
        self,
        ticket_id: str,
        decision: Literal["approve", "reject"],
        staff: str,
        note: str = "",
    ) -> dict[str, Any]:
        """Resume interrupted workflow for staff approve/reject decision.

        Never accepts modified amount/SKU from caller; always re-checks canonical DB state.
        Repeated approve calls on an already-approved ticket return duplicate=True with 1 ledger row.
        """
        if decision not in {"approve", "reject"}:
            return {
                "ok": False,
                "error": "INVALID_DECISION",
                "hint": "decision phải là 'approve' hoặc 'reject'.",
            }
        if not staff or not str(staff).strip():
            return {
                "ok": False,
                "error": "MISSING_STAFF",
                "hint": "Cần mã/tên nhân viên thực hiện quyết định.",
            }

        existing = self.ticket_store.get_ticket_raw(ticket_id)
        if existing is None:
            return {
                "ok": False,
                "error": "TICKET_NOT_FOUND",
                "hint": f"Không tìm thấy ticket {ticket_id}.",
            }

        if existing["status"] == "approved":
            return {
                "ok": True,
                "duplicate": True,
                "status": "approved",
                "ticket": existing,
                "ledger_count": self.ticket_store.count_ledger(ticket_id),
            }
        if existing["status"] in {"rejected", "needs_review", "resolved"}:
            return {
                "ok": False,
                "error": "TICKET_ALREADY_DECIDED",
                "status": existing["status"],
                "hint": f"Ticket {ticket_id} đang ở trạng thái {existing['status']} và đã bị khóa.",
                "ticket": existing,
            }

        thread_id = self.ticket_store.get_thread(ticket_id)
        if not thread_id:
            return {
                "ok": False,
                "error": "THREAD_NOT_FOUND",
                "hint": f"Không tìm thấy thread workflow cho ticket {ticket_id}.",
            }

        try:
            from langgraph.types import Command
        except ImportError as exc:
            raise RuntimeError("Cần cài langgraph để resume workflow HITL.") from exc

        config = {"configurable": {"thread_id": thread_id}}
        state = self.graph.invoke(
            Command(resume={"decision": decision, "staff": str(staff).strip(), "note": note}),
            config=config,
        )
        updated = self.ticket_store.get_ticket_raw(ticket_id) or state.get("ticket", {})
        return {
            "ok": not bool(state.get("error")),
            "duplicate": False,
            "status": updated.get("status", state.get("status")),
            "ticket": updated,
            "result": state.get("result"),
            "error": state.get("error") or None,
        }

    def get_ticket(
        self,
        ticket_id: str,
        actor_id: str,
        role: str = "customer",
    ) -> dict[str, Any] | None:
        """Fetch ticket enforcing customer ownership (staff/workflow may read all)."""
        return self.ticket_store.get_ticket(ticket_id, actor_id, role=role)

    def reply(self, ticket_id: str, text: str, staff: str) -> dict[str, Any]:
        """Add informational staff reply. NEVER approves or commits any transaction."""
        return self.ticket_store.add_reply(ticket_id, text, staff)


def _default_commit_adapter(
    store: SQLiteTicketStore,
    execute_fn: Callable[[str, dict[str, Any], dict[str, Any]], Any] | None = None,
) -> Callable[[str, dict[str, Any], str, str], dict[str, Any]]:
    def _commit(ticket_id: str, proposal: dict[str, Any], approved_by: str, note: str = "") -> dict[str, Any]:
        if not approved_by or not str(approved_by).strip():
            return {"ok": False, "error": "FORBIDDEN_MISSING_APPROVER"}
        if execute_fn is not None:
            tool_name = "commit_refund" if proposal["action"] == "refund" else "commit_return"
            gate_res = execute_fn(
                tool_name,
                {"ticket_id": ticket_id, "proposal": proposal, "note": note},
                {"role": "workflow", "approved_by": approved_by, "ticket_id": ticket_id},
            )
            ok = gate_res.get("ok") if isinstance(gate_res, dict) else getattr(gate_res, "ok", False)
            if not ok:
                err = gate_res.get("error") if isinstance(gate_res, dict) else getattr(gate_res, "error", "FORBIDDEN")
                return {"ok": False, "error": err or "FORBIDDEN"}
        return store.commit_transaction(ticket_id, proposal, approved_by=approved_by, decision_note=note)

    return _commit


def make_default_service(
    db_path: str | Path = DEFAULT_DB_PATH,
    checkpoint_db_path: str | Path | None = None,
    *,
    checkpointer: Any = None,
    execute_fn: Callable[[str, dict[str, Any], dict[str, Any]], Any] | None = None,
) -> WorkflowService:
    """Create a wired WorkflowService backed by SQLiteTicketStore and SqliteSaver."""
    store = SQLiteTicketStore(db_path)
    saver = checkpointer
    if saver is None:
        cp_path = Path(checkpoint_db_path) if checkpoint_db_path else Path(db_path).with_suffix(".checkpoints.sqlite3")
        saver = make_sqlite_checkpointer(cp_path)

    graph = build_graph(
        create_or_get_ticket=store.create_or_get_ticket_for_proposal,
        load_ticket=store.get_ticket_raw,
        recheck=store.recheck_proposal,
        commit=_default_commit_adapter(store, execute_fn=execute_fn),
        save_decision=store.save_decision,
        checkpointer=saver,
    )
    return WorkflowService(graph=graph, ticket_store=store, checkpointer=saver)


_DEFAULT_SERVICE: WorkflowService | None = None


def configure_default_service(service: WorkflowService) -> None:
    global _DEFAULT_SERVICE
    _DEFAULT_SERVICE = service


def _get_default_service() -> WorkflowService:
    if _DEFAULT_SERVICE is None:
        return make_default_service()
    return _DEFAULT_SERVICE


def start(proposal: Any, ticket_id: str | None = None) -> dict[str, Any]:
    return _get_default_service().start(proposal, ticket_id=ticket_id)


def list_pending() -> list[dict[str, Any]]:
    return _get_default_service().list_pending()


def decide(
    ticket_id: str,
    decision: Literal["approve", "reject"],
    staff: str,
    note: str = "",
) -> dict[str, Any]:
    return _get_default_service().decide(ticket_id, decision, staff, note=note)


def get_ticket(
    ticket_id: str,
    actor_id: str,
    role: str = "customer",
) -> dict[str, Any] | None:
    return _get_default_service().get_ticket(ticket_id, actor_id, role=role)


def reply(ticket_id: str, text: str, staff: str) -> dict[str, Any]:
    return _get_default_service().reply(ticket_id, text, staff)


__all__ = [
    "WorkflowService",
    "configure_default_service",
    "decide",
    "get_ticket",
    "list_pending",
    "make_default_service",
    "reply",
    "start",
]
