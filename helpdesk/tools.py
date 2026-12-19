"""Read-only order and inventory lookups for SAL."""

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, TypeAdapter, ValidationError

from .schemas import ORDER_ID_PATTERN

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
ORDERS_PATH = DATA_DIR / "orders.json"
INVENTORY_PATH = DATA_DIR / "inventory.json"
SKU_PATTERN = r"(?:LT|PC)[0-9]{2}"

OrderCode = Annotated[str, Field(pattern=rf"^{ORDER_ID_PATTERN}$", examples=["TM1001"])]
ProductCode = Annotated[str, Field(pattern=rf"^{SKU_PATTERN}$", examples=["LT01"])]


def _normalize_code(value: object) -> object:
    return value.strip().upper() if isinstance(value, str) else value


class TrackOrderArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    order_id: Annotated[OrderCode, BeforeValidator(_normalize_code)]


class CheckStockArgs(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    sku: Annotated[ProductCode, BeforeValidator(_normalize_code)]


class OrderSummary(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    order_id: OrderCode
    status: Literal["processing", "in_transit", "delivered", "cancelled"]
    estimated_delivery: date | None


class StockSummary(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")

    sku: ProductCode
    name: Annotated[str, Field(min_length=1)]
    quantity: Annotated[int, Field(ge=0)]


ORDER_ROWS = TypeAdapter(list[OrderSummary])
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


def track_order(order_id: str) -> dict[str, object]:
    """Tra trạng thái và ngày giao dự kiến của một đơn, ví dụ TM1001."""
    try:
        code = TrackOrderArgs(order_id=order_id).order_id
    except ValidationError:
        return _error("INVALID_INPUT", "Mã đơn gồm TM và 4 chữ số, ví dụ TM1001.")
    return _lookup(
        ORDERS_PATH, ORDER_ROWS, "order_id", code, "Hãy kiểm tra lại mã trên xác nhận đơn hàng."
    )


def check_stock(sku: str) -> dict[str, object]:
    """Tra tên và số lượng còn trong kho của một SKU, ví dụ LT01."""
    try:
        code = CheckStockArgs(sku=sku).sku
    except ValidationError:
        return _error("INVALID_INPUT", "SKU gồm LT hoặc PC và 2 chữ số, ví dụ LT01.")
    return _lookup(INVENTORY_PATH, STOCK_ROWS, "sku", code, "Hãy kiểm tra lại SKU của mẫu máy.")


TOOLS = {"track_order": track_order, "check_stock": check_stock}
TOOL_SCHEMAS = {
    "track_order": {
        "type": "function",
        "function": {
            "name": "track_order",
            "description": track_order.__doc__,
            "parameters": TrackOrderArgs.model_json_schema(),
        },
    },
    "check_stock": {
        "type": "function",
        "function": {
            "name": "check_stock",
            "description": check_stock.__doc__,
            "parameters": CheckStockArgs.model_json_schema(),
        },
    },
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Chạy trực tiếp tool tra cứu của SAL")
    parser.add_argument("tool", choices=TOOLS)
    parser.add_argument("code", help="Mã đơn TM1001 hoặc SKU LT01")
    args = parser.parse_args()
    result = TOOLS[args.tool](args.code)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
