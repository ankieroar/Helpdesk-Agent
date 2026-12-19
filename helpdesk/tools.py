"""Read/write tool implementations and 4-part Tool Contracts for SAL (B2.1, B2.2)."""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sqlite3
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError

from .schemas import ORDER_ID_PATTERN
from .store import (
    _normalize_evidence,
    _utc_now_iso,
    ensure_db,
    next_ticket_id,
    open_db,
    row_to_ticket_dict,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
ORDERS_PATH = DATA_DIR / "orders.json"
INVENTORY_PATH = DATA_DIR / "inventory.json"
SKU_PATTERN = r"(?:LT|PC)[0-9]{2}"
CUSTOMER_ID_PATTERN = r"KH[0-9]{3}"

OrderCode = Annotated[str, Field(pattern=rf"^{ORDER_ID_PATTERN}$", examples=["TM1001"])]
ProductCode = Annotated[str, Field(pattern=rf"^{SKU_PATTERN}$", examples=["LT01"])]
CustomerCode = Annotated[str, Field(pattern=rf"^{CUSTOMER_ID_PATTERN}$", examples=["KH003"])]


def _normalize_code(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


class TrackOrderArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    order_id: Annotated[OrderCode, BeforeValidator(_normalize_code)]


class CheckStockArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    sku: Annotated[ProductCode, BeforeValidator(_normalize_code)]


class GetOrderDetailArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    order_id: Annotated[OrderCode, BeforeValidator(_normalize_code)]
    customer_id: Annotated[CustomerCode, BeforeValidator(_normalize_code)]


class CreateTicketArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["return", "refund", "support"]
    customer_id: Annotated[CustomerCode, BeforeValidator(_normalize_code)]
    order_id: Annotated[OrderCode, BeforeValidator(_normalize_code)] | None = None
    summary: Annotated[str, Field(min_length=1, max_length=500)]
    evidence: Any = None
    idempotency_key: str | None = None
    sku: Annotated[ProductCode, BeforeValidator(_normalize_code)] | None = None
    amount_vnd: Annotated[int, Field(ge=0)] | None = None
    reason: str = ""
    citation_ids: list[str] = Field(default_factory=list)


class OrderSummary(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    order_id: OrderCode
    status: Literal["processing", "in_transit", "delivered", "cancelled"]
    estimated_delivery: date | None


class OrderItemDetail(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    sku: ProductCode
    quantity: Annotated[int, Field(ge=1)]
    unit_price_vnd: Annotated[int, Field(ge=0)]


class OrderDetailRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    order_id: OrderCode
    customer_id: CustomerCode
    status: Literal["processing", "in_transit", "delivered", "cancelled"]
    estimated_delivery: date | None = None
    delivered_at: date | None = None
    items: list[OrderItemDetail] = Field(default_factory=list)


class StockSummary(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    sku: ProductCode
    name: Annotated[str, Field(min_length=1)]
    quantity: Annotated[int, Field(ge=0)]


ORDER_ROWS = TypeAdapter(list[OrderSummary])
ORDER_DETAIL_ROWS = TypeAdapter(list[OrderDetailRow])
STOCK_ROWS = TypeAdapter(list[StockSummary])


def _error(code: str, hint: str) -> dict[str, object]:
    return {"ok": False, "error": code, "hint": hint}


def _lookup(
    path: Path,
    records: TypeAdapter[list[OrderSummary]] | TypeAdapter[list[StockSummary]],
    key: str,
    code: str,
    not_found_hint: str,
) -> dict[str, object]:
    try:
        rows = records.validate_json(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValidationError):
        return _error("DATA_ERROR", "Không đọc được dữ liệu mẫu. Hãy liên hệ nhân viên.")

    matches = [row for row in rows if getattr(row, key) == code]
    if not matches:
        return _error("NOT_FOUND", not_found_hint)
    if len(matches) != 1:
        return _error("DATA_ERROR", "Dữ liệu mẫu có mã trùng. Hãy liên hệ nhân viên.")
    return {"ok": True, "data": matches[0].model_dump(mode="json")}


def track_order(order_id: str, *, db_path: str | Path | None = None) -> dict[str, object]:
    """Tra trạng thái và ngày giao dự kiến của một đơn, ví dụ TM1001."""
    try:
        code = TrackOrderArgs(order_id=order_id).order_id
    except ValidationError:
        return _error("INVALID_INPUT", "Mã đơn gồm TM và 4 chữ số, ví dụ TM1001.")
    if db_path is None:
        return _lookup(
            ORDERS_PATH, ORDER_ROWS, "order_id", code, "Hãy kiểm tra lại mã trên xác nhận đơn hàng."
        )
    try:
        target = ensure_db(db_path)
        with open_db(target) as conn:
            row = conn.execute(
                "SELECT order_id, status, estimated_delivery FROM orders WHERE order_id = ?",
                (code,),
            ).fetchone()
    except (OSError, sqlite3.Error):
        return _error("DATA_ERROR", "Không đọc được cơ sở dữ liệu đơn hàng. Hãy liên hệ nhân viên.")
    if row is None:
        return _error("NOT_FOUND", "Hãy kiểm tra lại mã trên xác nhận đơn hàng.")
    return {
        "ok": True,
        "data": {
            "order_id": row["order_id"],
            "status": row["status"],
            "estimated_delivery": row["estimated_delivery"],
        },
    }


def check_stock(sku: str, *, db_path: str | Path | None = None) -> dict[str, object]:
    """Tra tên và số lượng còn trong kho của một SKU, ví dụ LT01."""
    try:
        code = CheckStockArgs(sku=sku).sku
    except ValidationError:
        return _error("INVALID_INPUT", "SKU gồm LT hoặc PC và 2 chữ số, ví dụ LT01.")
    if db_path is None:
        return _lookup(INVENTORY_PATH, STOCK_ROWS, "sku", code, "Hãy kiểm tra lại SKU của mẫu máy.")
    try:
        target = ensure_db(db_path)
        with open_db(target) as conn:
            row = conn.execute(
                "SELECT sku, name, quantity FROM stock WHERE sku = ?",
                (code,),
            ).fetchone()
    except (OSError, sqlite3.Error):
        return _error("DATA_ERROR", "Không đọc được cơ sở dữ liệu tồn kho. Hãy liên hệ nhân viên.")
    if row is None:
        return _error("NOT_FOUND", "Hãy kiểm tra lại SKU của mẫu máy.")
    return {
        "ok": True,
        "data": {
            "sku": row["sku"],
            "name": row["name"],
            "quantity": int(row["quantity"]),
        },
    }


def get_order_detail(
    order_id: str,
    customer_id: str,
    *,
    db_path: str | Path | None = None,
) -> dict[str, object]:
    """Tra chi tiết đơn hàng (ngày nhận, danh sách SKU, giá mua) có kiểm tra chủ sở hữu đơn."""
    try:
        args = GetOrderDetailArgs(order_id=order_id, customer_id=customer_id)
    except ValidationError:
        return _error(
            "INVALID_INPUT",
            "Cần mã đơn dạng TM1003 và mã khách dạng KH003 để tra chi tiết đơn hàng.",
        )

    if db_path is None:
        try:
            rows = ORDER_DETAIL_ROWS.validate_json(ORDERS_PATH.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValidationError):
            return _error("DATA_ERROR", "Không đọc được dữ liệu đơn hàng. Hãy liên hệ nhân viên.")
        matches = [row for row in rows if row.order_id == args.order_id]
        if not matches:
            return _error("NOT_FOUND", "Không tìm thấy mã đơn. Hãy kiểm tra lại mã đơn hàng.")
        order = matches[0]
        if order.customer_id != args.customer_id:
            return _error(
                "FORBIDDEN",
                "Bạn chỉ có thể xem chi tiết hoặc thao tác trên đơn hàng thuộc tài khoản của mình.",
            )
        return {"ok": True, "data": order.model_dump(mode="json")}

    try:
        target = ensure_db(db_path)
        with open_db(target) as conn:
            order_row = conn.execute(
                """
                SELECT order_id, customer_id, status, estimated_delivery, delivered_at
                FROM orders WHERE order_id = ?
                """,
                (args.order_id,),
            ).fetchone()
            if order_row is None:
                return _error("NOT_FOUND", "Không tìm thấy mã đơn. Hãy kiểm tra lại mã đơn hàng.")
            if str(order_row["customer_id"]).upper() != args.customer_id:
                return _error(
                    "FORBIDDEN",
                    "Bạn chỉ có thể xem chi tiết hoặc thao tác trên đơn hàng thuộc tài khoản của mình.",
                )
            item_rows = conn.execute(
                """
                SELECT sku, quantity, unit_price_vnd
                FROM order_items WHERE order_id = ? ORDER BY sku
                """,
                (args.order_id,),
            ).fetchall()
    except (OSError, sqlite3.Error):
        return _error("DATA_ERROR", "Không đọc được cơ sở dữ liệu đơn hàng. Hãy liên hệ nhân viên.")

    return {
        "ok": True,
        "data": {
            "order_id": order_row["order_id"],
            "customer_id": order_row["customer_id"],
            "status": order_row["status"],
            "estimated_delivery": order_row["estimated_delivery"],
            "delivered_at": order_row["delivered_at"],
            "items": [
                {
                    "sku": r["sku"],
                    "quantity": int(r["quantity"]),
                    "unit_price_vnd": int(r["unit_price_vnd"]),
                }
                for r in item_rows
            ],
        },
    }


def create_ticket(
    kind: str,
    customer_id: str,
    order_id: str | None = None,
    summary: str = "",
    evidence: Any = None,
    idempotency_key: str | None = None,
    *,
    sku: str | None = None,
    amount_vnd: int | None = None,
    reason: str = "",
    citation_ids: list[str] | None = None,
    db_path: str | Path | None = None,
) -> dict[str, object]:
    """Tạo phiếu nháp đổi/hoàn hoặc phiếu hỗ trợ (mức 2, chống trùng theo idempotency_key)."""
    norm_kind = kind.strip().lower() if isinstance(kind, str) else ""
    if norm_kind not in {"return", "refund", "support"}:
        return _error("INVALID_KIND", "Loại phiếu phải là 'return', 'refund' hoặc 'support'.")

    norm_customer = _normalize_code(customer_id)
    if not isinstance(norm_customer, str) or not norm_customer:
        return _error("INVALID_INPUT", "Cần mã khách hàng hợp lệ (ví dụ KH003).")

    norm_order = _normalize_code(order_id) if order_id is not None and str(order_id).strip() else None
    if norm_kind in {"return", "refund"} and not norm_order:
        return _error(
            "MISSING_ORDER_ID",
            "Vui lòng cung cấp mã đơn hàng (ví dụ TM1003) để tạo phiếu đổi trả hoặc hoàn tiền.",
        )

    cleaned_summary = str(summary or "").strip() or f"Yêu cầu {norm_kind}"
    norm_sku = _normalize_code(sku) if sku is not None and str(sku).strip() else None
    idem = str(idempotency_key or "").strip() or f"{norm_kind}:{norm_customer}:{norm_order or 'none'}:{uuid4().hex[:10]}"

    try:
        target = ensure_db(db_path)
        with open_db(target) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if norm_order is not None:
                order_row = conn.execute(
                    "SELECT order_id, customer_id FROM orders WHERE order_id = ?",
                    (norm_order,),
                ).fetchone()
                if order_row is None:
                    return _error("NOT_FOUND", "Không tìm thấy mã đơn. Hãy kiểm tra lại mã đơn hàng.")
                if str(order_row["customer_id"]).upper() != norm_customer:
                    return _error(
                        "FORBIDDEN",
                        "Bạn chỉ có thể tạo phiếu đổi/hoàn trên đơn hàng thuộc tài khoản của mình.",
                    )

            existing = conn.execute(
                "SELECT * FROM tickets WHERE idempotency_key = ?",
                (idem,),
            ).fetchone()
            if existing is not None:
                data = row_to_ticket_dict(existing)
                data["duplicate"] = True
                return {"ok": True, "data": data}

            ticket_id = next_ticket_id(conn)
            status = "open" if norm_kind == "support" else "draft"
            conn.execute(
                """
                INSERT INTO tickets(
                    ticket_id, kind, customer_id, status, order_id, sku, amount_vnd,
                    summary, reason, citation_ids_json, evidence_json, idempotency_key, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket_id,
                    norm_kind,
                    norm_customer,
                    status,
                    norm_order,
                    norm_sku,
                    amount_vnd,
                    cleaned_summary,
                    str(reason or ""),
                    json.dumps(list(citation_ids or ()), ensure_ascii=False),
                    json.dumps(_normalize_evidence(evidence), ensure_ascii=False),
                    idem,
                    _utc_now_iso(),
                ),
            )
            created = conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
    except (OSError, sqlite3.Error) as exc:
        return _error("DATA_ERROR", f"Không thể lưu phiếu vào cơ sở dữ liệu: {exc}")

    data = row_to_ticket_dict(created)
    data["duplicate"] = False
    return {"ok": True, "data": data}


TOOLS = {
    "track_order": track_order,
    "check_stock": check_stock,
    "get_order_detail": get_order_detail,
    "create_ticket": create_ticket,
}

TOOL_SCHEMAS = {
    "track_order": {
        "type": "function",
        "function": {
            "name": "track_order",
            "description": track_order.__doc__,
            "when_to_use": "Dùng khi khách hỏi trạng thái giao hàng hoặc ngày giao dự kiến theo mã đơn TMxxxx.",
            "parameters": TrackOrderArgs.model_json_schema(),
            "example": {"order_id": "TM1001"},
        },
    },
    "check_stock": {
        "type": "function",
        "function": {
            "name": "check_stock",
            "description": check_stock.__doc__,
            "when_to_use": "Dùng khi khách hỏi tồn kho theo SKU (LTxx/PCxx) hoặc kiểm tra hàng thay thế khi đổi máy.",
            "parameters": CheckStockArgs.model_json_schema(),
            "example": {"sku": "LT01"},
        },
    },
    "get_order_detail": {
        "type": "function",
        "function": {
            "name": "get_order_detail",
            "description": get_order_detail.__doc__,
            "when_to_use": "Dùng trong luồng đổi/hoàn để lấy ngày nhận, danh sách SKU và giá mua của đơn thuộc đúng khách hàng.",
            "parameters": GetOrderDetailArgs.model_json_schema(),
            "example": {"order_id": "TM1003", "customer_id": "KH003"},
        },
    },
    "create_ticket": {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": create_ticket.__doc__,
            "when_to_use": "Dùng để lập phiếu nháp đổi/hoàn (cần order_id) hoặc phiếu support chuyển nhân viên (không cần order_id).",
            "parameters": CreateTicketArgs.model_json_schema(),
            "example": {
                "kind": "refund",
                "customer_id": "KH003",
                "order_id": "TM1003",
                "summary": "Lỗi phần cứng màn hình",
                "idempotency_key": "refund:KH003:TM1003:LT02",
            },
        },
    },
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy trực tiếp tool tra cứu của SAL")
    parser.add_argument("tool", choices=("track_order", "check_stock"))
    parser.add_argument("code", help="Mã đơn TM1001 hoặc SKU LT01")
    args = parser.parse_args()
    result = TOOLS[args.tool](args.code)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
