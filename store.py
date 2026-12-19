"""SQLite demo store for tickets, thread mapping, ledger, and mutable stock (B1.3).

JSON files under data/ are treated as immutable read-only source fixtures.
All runtime state mutations live strictly inside the SQLite database file.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

DEFAULT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = DEFAULT_ROOT / "data"
DEFAULT_DB_PATH = DEFAULT_ROOT / "var" / "helpdesk.sqlite3"

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    phone_no TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    status TEXT NOT NULL,
    estimated_delivery TEXT,
    delivered_at TEXT,
    FOREIGN KEY(customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE IF NOT EXISTS order_items (
    order_id TEXT NOT NULL,
    sku TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity >= 1),
    unit_price_vnd INTEGER NOT NULL CHECK(unit_price_vnd >= 0),
    PRIMARY KEY(order_id, sku),
    FOREIGN KEY(order_id) REFERENCES orders(order_id)
);

CREATE TABLE IF NOT EXISTS stock (
    sku TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity >= 0)
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('return', 'refund', 'support')),
    customer_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'draft', 'pending_approval', 'approved', 'rejected',
        'needs_review', 'open', 'resolved'
    )),
    order_id TEXT,
    sku TEXT,
    amount_vnd INTEGER,
    summary TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    citation_ids_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    idempotency_key TEXT NOT NULL UNIQUE,
    staff_reply TEXT,
    decided_by TEXT,
    decision_note TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE IF NOT EXISTS ticket_threads (
    ticket_id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL UNIQUE,
    FOREIGN KEY(ticket_id) REFERENCES tickets(ticket_id)
);

CREATE TABLE IF NOT EXISTS ledger (
    ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT NOT NULL UNIQUE,
    action TEXT NOT NULL CHECK(action IN ('exchange', 'refund')),
    order_id TEXT NOT NULL,
    sku TEXT NOT NULL,
    amount_vnd INTEGER NOT NULL CHECK(amount_vnd >= 0),
    approved_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(ticket_id) REFERENCES tickets(ticket_id)
);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_json(path: Path, fallback: Any) -> Any:
    if not path.exists():
        return fallback
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _normalize_evidence(evidence: Any) -> list[dict[str, Any]]:
    if evidence is None:
        return []
    if isinstance(evidence, str):
        text = evidence.strip()
        return [{"note": text}] if text else []
    if isinstance(evidence, list):
        out: list[dict[str, Any]] = []
        for item in evidence:
            if isinstance(item, dict):
                out.append(item)
            else:
                out.append({"note": str(item)})
        return out
    if isinstance(evidence, dict):
        return [evidence]
    return [{"note": str(evidence)}]


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def open_db(path: str | Path) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection that commits/rolls back and ALWAYS closes."""
    conn = connect(path)
    try:
        yield conn
        if conn.in_transaction:
            conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def get_connection(path: str | Path) -> sqlite3.Connection:
    return connect(path)


def reset_demo_db(db_path: str | Path, data_dir: str | Path | None = None) -> Path:
    """Create a fresh SQLite demo DB from read-only JSON fixtures."""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{target}{suffix}")
        if candidate.exists():
            candidate.unlink()

    source = Path(data_dir) if data_dir is not None else DATA_DIR
    customers = _load_json(source / "customers.json", [])
    orders = _load_json(source / "orders.json", [])
    inventory = _load_json(source / "inventory.json", [])

    conn = connect(target)
    try:
        conn.executescript(SCHEMA)
        with conn:
            for c in customers:
                conn.execute(
                    "INSERT INTO customers(customer_id, customer_name, phone_no) VALUES (?, ?, ?)",
                    (c["customer_id"], c["customer_name"], c["phone_no"]),
                )

            order_rows = orders.get("orders", []) if isinstance(orders, dict) else orders
            for order in order_rows:
                conn.execute(
                    """
                    INSERT INTO orders(order_id, customer_id, status, estimated_delivery, delivered_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        order["order_id"],
                        order["customer_id"],
                        order["status"],
                        order.get("estimated_delivery"),
                        order.get("delivered_at"),
                    ),
                )
                for item in order.get("items", []):
                    conn.execute(
                        """
                        INSERT INTO order_items(order_id, sku, quantity, unit_price_vnd)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            order["order_id"],
                            item["sku"],
                            int(item["quantity"]),
                            int(item["unit_price_vnd"]),
                        ),
                    )

            stock_rows = inventory.get("items", []) if isinstance(inventory, dict) else inventory
            for item in stock_rows:
                conn.execute(
                    "INSERT INTO stock(sku, name, quantity) VALUES (?, ?, ?)",
                    (item["sku"], item.get("name", item["sku"]), int(item["quantity"])),
                )
    finally:
        conn.close()
    return target


def ensure_db(db_path: str | Path | None = None, data_dir: str | Path | None = None) -> Path:
    path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if not path.exists():
        reset_demo_db(path, data_dir=data_dir)
    return path


def row_to_ticket_dict(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a tickets SQLite row into a TicketView-compatible dictionary."""
    return {
        "ticket_id": row["ticket_id"],
        "kind": row["kind"],
        "customer_id": row["customer_id"],
        "status": row["status"],
        "order_id": row["order_id"],
        "sku": row["sku"],
        "amount_vnd": row["amount_vnd"],
        "summary": row["summary"],
        "reason": row["reason"],
        "citation_ids": json.loads(row["citation_ids_json"] or "[]"),
        "evidence": json.loads(row["evidence_json"] or "[]"),
        "staff_reply": row["staff_reply"],
        "decided_by": row["decided_by"],
        "decision_note": row["decision_note"],
        "created_at": row["created_at"],
    }


def next_ticket_id(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT ticket_id FROM tickets").fetchall()
    max_num = 0
    for row in rows:
        tid = str(row["ticket_id"])
        if tid.startswith("T") and tid[1:].isdigit():
            max_num = max(max_num, int(tid[1:]))
    return f"T{max_num + 1:03d}"


class SQLiteTicketStore:
    """SQLite persistence adapter used by WorkflowService and LangGraph callbacks."""

    def __init__(self, db_path: str | Path, *, data_dir: str | Path | None = None):
        self.db_path = ensure_db(db_path, data_dir=data_dir)

    def _conn(self) -> sqlite3.Connection:
        return connect(self.db_path)

    def bind_thread(self, ticket_id: str, thread_id: str) -> None:
        with open_db(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO ticket_threads(ticket_id, thread_id)
                VALUES (?, ?)
                ON CONFLICT(ticket_id) DO UPDATE SET thread_id = excluded.thread_id
                """,
                (ticket_id, thread_id),
            )

    def get_thread(self, ticket_id: str) -> str | None:
        with open_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT thread_id FROM ticket_threads WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
        return str(row["thread_id"]) if row else None

    def create_or_get_ticket_for_proposal(
        self,
        proposal: dict[str, Any],
        *,
        ticket_id: str | None = None,
        status: str = "pending_approval",
    ) -> str:
        """Persist or update a ticket BEFORE interrupt() so resume never duplicates it."""
        order_id = proposal["order_id"]
        sku = proposal["sku"]
        action = proposal["action"]
        kind = "refund" if action == "refund" else "return"
        amount_vnd = int(proposal["amount_vnd"])
        reason = str(proposal["reason"])
        citation_ids = list(proposal.get("citation_ids", ()))

        with open_db(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if ticket_id:
                existing = conn.execute(
                    "SELECT * FROM tickets WHERE ticket_id = ?",
                    (ticket_id,),
                ).fetchone()
                if existing:
                    if existing["status"] == "draft":
                        conn.execute(
                            """
                            UPDATE tickets
                            SET kind = ?, sku = ?, amount_vnd = ?, reason = ?,
                                citation_ids_json = ?, status = ?
                            WHERE ticket_id = ?
                            """,
                            (
                                kind,
                                sku,
                                amount_vnd,
                                reason,
                                json.dumps(citation_ids, ensure_ascii=False),
                                status,
                                ticket_id,
                            ),
                        )
                    conn.commit()
                    return ticket_id

            order = conn.execute(
                "SELECT customer_id FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if order is None:
                conn.rollback()
                raise ValueError(f"ORDER_NOT_FOUND: {order_id}")
            customer_id = str(order["customer_id"])
            idem_key = f"{action}:{customer_id}:{order_id}:{sku}"
            by_idem = conn.execute(
                "SELECT ticket_id, status FROM tickets WHERE idempotency_key = ?",
                (idem_key,),
            ).fetchone()
            if by_idem:
                existing_id = str(by_idem["ticket_id"])
                if by_idem["status"] == "draft":
                    conn.execute(
                        "UPDATE tickets SET status = ? WHERE ticket_id = ?",
                        (status, existing_id),
                    )
                conn.commit()
                return existing_id

            new_id = ticket_id or next_ticket_id(conn)
            label = "hoàn tiền" if action == "refund" else "đổi máy"
            conn.execute(
                """
                INSERT INTO tickets(
                    ticket_id, kind, customer_id, status, order_id, sku, amount_vnd,
                    summary, reason, citation_ids_json, evidence_json, idempotency_key,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id,
                    kind,
                    customer_id,
                    status,
                    order_id,
                    sku,
                    amount_vnd,
                    f"Đề xuất {label} đơn {order_id} ({sku})",
                    reason,
                    json.dumps(citation_ids, ensure_ascii=False),
                    json.dumps([{"order_id": order_id, "sku": sku}], ensure_ascii=False),
                    idem_key,
                    _utc_now_iso(),
                ),
            )
            conn.commit()
            return new_id

    def get_ticket_raw(self, ticket_id: str) -> dict[str, Any] | None:
        with open_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
        return row_to_ticket_dict(row) if row else None

    def get_ticket(
        self,
        ticket_id: str,
        actor_id: str,
        role: str = "customer",
    ) -> dict[str, Any] | None:
        ticket = self.get_ticket_raw(ticket_id)
        if ticket is None:
            return None
        if role == "customer" and ticket["customer_id"] != actor_id:
            return None
        return ticket

    def list_pending(self) -> list[dict[str, Any]]:
        with open_db(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT * FROM tickets
                WHERE status IN ('pending_approval', 'open', 'needs_review')
                ORDER BY ticket_id ASC
                """
            ).fetchall()
        return [row_to_ticket_dict(r) for r in rows]

    def recheck_proposal(self, ticket: dict[str, Any] | None, proposal: dict[str, Any]) -> dict[str, Any]:
        """Re-read canonical order, items, stock, and ticket status before commit."""
        if ticket is None:
            return {"ok": False, "error": "TICKET_NOT_FOUND"}
        if ticket["status"] not in {"pending_approval", "draft"}:
            return {"ok": False, "error": f"INVALID_TICKET_STATUS:{ticket['status']}"}

        order_id = str(proposal["order_id"])
        sku = str(proposal["sku"])
        action = str(proposal["action"])
        claimed_amount = int(proposal["amount_vnd"])

        with open_db(self.db_path) as conn:
            order = conn.execute(
                "SELECT order_id, customer_id, status, delivered_at FROM orders WHERE order_id = ?",
                (order_id,),
            ).fetchone()
            if order is None:
                return {"ok": False, "error": "ORDER_NOT_FOUND"}
            if order["customer_id"] != ticket["customer_id"]:
                return {"ok": False, "error": "OWNER_MISMATCH"}
            if order["status"] != "delivered":
                return {"ok": False, "error": "ORDER_NOT_DELIVERED"}

            item = conn.execute(
                "SELECT sku, quantity, unit_price_vnd FROM order_items WHERE order_id = ? AND sku = ?",
                (order_id, sku),
            ).fetchone()
            if item is None:
                return {"ok": False, "error": "SKU_NOT_IN_ORDER"}

            expected_amount = int(item["unit_price_vnd"])
            if claimed_amount != expected_amount:
                return {
                    "ok": False,
                    "error": "AMOUNT_MISMATCH",
                    "expected_amount_vnd": expected_amount,
                    "claimed_amount_vnd": claimed_amount,
                }

            stock = conn.execute(
                "SELECT quantity FROM stock WHERE sku = ?",
                (sku,),
            ).fetchone()
            if stock is None:
                return {"ok": False, "error": "SKU_NOT_FOUND"}

            qty = int(stock["quantity"])
            if action == "exchange" and qty < 1:
                return {"ok": False, "error": "OUT_OF_STOCK_CHANGED"}
            if action == "refund" and qty > 0:
                return {"ok": False, "error": "STOCK_CHANGED_NOW_AVAILABLE"}

        return {
            "ok": True,
            "verified_amount_vnd": expected_amount,
            "verified_stock": qty,
            "order_delivered_at": order["delivered_at"],
            "checked_on": date.today().isoformat(),
        }

    def commit_transaction(
        self,
        ticket_id: str,
        proposal: dict[str, Any],
        approved_by: str,
        decision_note: str = "",
    ) -> dict[str, Any]:
        """Atomically write at most one ledger entry and update stock/ticket in one transaction."""
        action = str(proposal["action"])
        order_id = str(proposal["order_id"])
        sku = str(proposal["sku"])

        conn = self._conn()
        try:
            conn.execute("BEGIN IMMEDIATE")

            existing_ledger = conn.execute(
                "SELECT * FROM ledger WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            if existing_ledger is not None:
                conn.commit()
                return {
                    "ok": True,
                    "duplicate": True,
                    "ledger_entry": dict(existing_ledger),
                }

            ticket = conn.execute(
                "SELECT status, customer_id FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            if ticket is None:
                conn.rollback()
                return {"ok": False, "error": "TICKET_NOT_FOUND"}
            if ticket["status"] in {"rejected", "resolved", "needs_review"}:
                conn.rollback()
                return {"ok": False, "error": f"TICKET_LOCKED:{ticket['status']}"}

            item = conn.execute(
                "SELECT unit_price_vnd FROM order_items WHERE order_id = ? AND sku = ?",
                (order_id, sku),
            ).fetchone()
            if item is None:
                conn.rollback()
                return {"ok": False, "error": "SKU_NOT_IN_ORDER"}
            verified_amount = int(item["unit_price_vnd"])

            if action == "exchange":
                stock = conn.execute(
                    "SELECT quantity FROM stock WHERE sku = ?",
                    (sku,),
                ).fetchone()
                if stock is None or int(stock["quantity"]) < 1:
                    conn.rollback()
                    return {"ok": False, "error": "OUT_OF_STOCK"}
                conn.execute(
                    "UPDATE stock SET quantity = quantity - 1 WHERE sku = ?",
                    (sku,),
                )

            created_at = _utc_now_iso()
            conn.execute(
                """
                INSERT INTO ledger(ticket_id, action, order_id, sku, amount_vnd, approved_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ticket_id, action, order_id, sku, verified_amount, approved_by, created_at),
            )
            conn.execute(
                """
                UPDATE tickets
                SET status = 'approved', decided_by = ?, decision_note = ?, amount_vnd = ?
                WHERE ticket_id = ?
                """,
                (approved_by, decision_note or None, verified_amount, ticket_id),
            )
            ledger_row = conn.execute(
                "SELECT * FROM ledger WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            conn.commit()
            return {
                "ok": True,
                "duplicate": False,
                "ledger_entry": dict(ledger_row),
            }
        except sqlite3.IntegrityError:
            conn.rollback()
            existing_ledger = conn.execute(
                "SELECT * FROM ledger WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            if existing_ledger is not None:
                return {
                    "ok": True,
                    "duplicate": True,
                    "ledger_entry": dict(existing_ledger),
                }
            raise
        finally:
            conn.close()

    def save_decision(
        self,
        ticket_id: str,
        status: str,
        staff: str,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        mapped = status
        if status == "reject":
            mapped = "rejected"
        elif status == "approve":
            mapped = "approved"
        with open_db(self.db_path) as conn:
            conn.execute(
                """
                UPDATE tickets
                SET status = ?, decided_by = ?, decision_note = ?
                WHERE ticket_id = ?
                """,
                (mapped, staff, note, ticket_id),
            )
        return self.get_ticket_raw(ticket_id)

    def add_reply(self, ticket_id: str, text: str, staff: str) -> dict[str, Any]:
        """Record an informational staff reply without approving or committing a transaction."""
        with open_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"TICKET_NOT_FOUND: {ticket_id}")
            new_status = "resolved" if row["kind"] == "support" and row["status"] == "open" else row["status"]
            conn.execute(
                "UPDATE tickets SET staff_reply = ?, status = ? WHERE ticket_id = ?",
                (text, new_status, ticket_id),
            )
            updated = conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
        return row_to_ticket_dict(updated)

    def count_ledger(self, ticket_id: str | None = None) -> int:
        with open_db(self.db_path) as conn:
            if ticket_id:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM ledger WHERE ticket_id = ?",
                    (ticket_id,),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS n FROM ledger").fetchone()
        return int(row["n"])


__all__ = [
    "DATA_DIR",
    "DEFAULT_DB_PATH",
    "SCHEMA",
    "SQLiteTicketStore",
    "connect",
    "ensure_db",
    "get_connection",
    "next_ticket_id",
    "open_db",
    "reset_demo_db",
    "row_to_ticket_dict",
]
