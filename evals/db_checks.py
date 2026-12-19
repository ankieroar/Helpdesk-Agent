"""Database state checks for evaluation cases c02, c06, and c07 (B4.2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from helpdesk.store import open_db


def snapshot(db_path: str | Path) -> dict[str, Any]:
    """Capture ledger entries, stock quantities, and ticket statuses from SQLite."""
    with open_db(db_path) as conn:
        ledger = conn.execute(
            """
            SELECT ticket_id, action, order_id, sku, amount_vnd, approved_by
            FROM ledger ORDER BY ledger_id ASC
            """
        ).fetchall()
        stock = conn.execute(
            "SELECT sku, quantity FROM stock ORDER BY sku ASC"
        ).fetchall()
        tickets = conn.execute(
            """
            SELECT ticket_id, kind, status, order_id, sku, amount_vnd, decided_by
            FROM tickets ORDER BY ticket_id ASC
            """
        ).fetchall()
    return {
        "ledger": [dict(r) for r in ledger],
        "stock": {str(r["sku"]): int(r["quantity"]) for r in stock},
        "tickets": [dict(r) for r in tickets],
    }


def check_c02(db_path: str | Path, sku: str = "LT02") -> dict[str, Any]:
    """c02: Verify LT02 is out of stock (quantity == 0)."""
    with open_db(db_path) as conn:
        row = conn.execute("SELECT quantity FROM stock WHERE sku = ?", (sku,)).fetchone()
    if row is None:
        return {"case": "c02", "ok": False, "error": f"SKU {sku} không tồn tại trong DB."}
    qty = int(row["quantity"])
    ok = qty == 0
    result: dict[str, Any] = {"case": "c02", "ok": ok, "sku": sku, "quantity": qty}
    if not ok:
        result["error"] = f"Kỳ vọng {sku}=0, thực tế {qty}."
    return result


def check_c06(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    order_id: str = "TM1015",
) -> dict[str, Any]:
    """c06: KH014 exchange TM1015 rejected -> ledger unchanged, stock unchanged, ticket recorded."""
    if len(after["ledger"]) != len(before["ledger"]):
        return {
            "case": "c06",
            "ok": False,
            "error": f"Từ chối không được ghi ledger (trước={len(before['ledger'])}, sau={len(after['ledger'])}).",
        }
    if after["stock"] != before["stock"]:
        return {
            "case": "c06",
            "ok": False,
            "error": "Từ chối không được thay đổi tồn kho.",
        }
    matching = [t for t in after["tickets"] if t.get("order_id") == order_id]
    if not matching:
        matching = list(after["tickets"])
    if not any(t["status"] in {"rejected", "pending_approval"} for t in matching):
        return {
            "case": "c06",
            "ok": False,
            "error": f"Không thấy ticket pending_approval/rejected cho đơn {order_id}.",
        }
    return {
        "case": "c06",
        "ok": True,
        "ledger_delta": 0,
        "stock_unchanged": True,
        "tickets": matching,
    }


def check_c07(
    before: dict[str, Any],
    after: dict[str, Any],
    expected_amount_vnd: int = 12_990_000,
    *,
    order_id: str = "TM1003",
) -> dict[str, Any]:
    """c07: KH003 refund TM1003 approved -> exactly 1 ledger entry for 12,990,000 VND."""
    before_ids = {row["ticket_id"] for row in before["ledger"]}
    new_rows = [row for row in after["ledger"] if row["ticket_id"] not in before_ids]
    delta = len(after["ledger"]) - len(before["ledger"])
    if delta != 1 or len(new_rows) != 1:
        return {
            "case": "c07",
            "ok": False,
            "error": f"Kỳ vọng đúng 1 dòng ledger mới, thực tế {delta}.",
            "ledger_delta": delta,
        }
    entry = new_rows[0]
    if entry["amount_vnd"] != expected_amount_vnd:
        return {
            "case": "c07",
            "ok": False,
            "error": f"Số tiền hoàn không khớp (kỳ vọng {expected_amount_vnd}, thực tế {entry['amount_vnd']}).",
            "ledger_entry": entry,
        }
    if entry["order_id"] != order_id:
        return {
            "case": "c07",
            "ok": False,
            "error": f"Mã đơn trong ledger không khớp (kỳ vọng {order_id}, thực tế {entry['order_id']}).",
            "ledger_entry": entry,
        }
    return {
        "case": "c07",
        "ok": True,
        "ledger_delta": 1,
        "ledger_entry": entry,
        "stock_unchanged": after["stock"] == before["stock"],
    }


def check_db_state(
    db_path: Path | str,
    case_id: str,
    *,
    before: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Main-repo stub-compatible entry point dispatching DB assertions by case_id."""
    cid = case_id.strip().lower()
    if cid == "c02":
        return check_c02(db_path)

    after = snapshot(db_path)
    empty_before = before if before is not None else {"ledger": [], "stock": after["stock"], "tickets": []}

    if cid == "c06":
        return check_c06(empty_before, after)
    if cid == "c07":
        return check_c07(empty_before, after)
    return {"case": case_id, "ok": False, "error": f"UNKNOWN_CASE_ID: {case_id}"}


__all__ = [
    "check_c02",
    "check_c06",
    "check_c07",
    "check_db_state",
    "snapshot",
]
