"""Return/refund eligibility assessment against policy and stock. Owned by C (C3.2)."""

from datetime import date
from typing import Any

from .contracts import NeedsInput, OrderDetail, OrderItem, Proposal
from .utterance import normalize

RETURN_WINDOW_DAYS = 7

_EXCLUSION_MARKERS: tuple[str, ...] = (
    "roi vo",
    "bi roi",
    "vao nuoc",
    "do nuoc",
    "tu y thao",
    "thao sua",
    "nguon dien sai",
)


def _is_excluded_reason(reason: str) -> bool:
    norm = normalize(reason)
    return any(marker in norm for marker in _EXCLUSION_MARKERS)


def assess_return(
    order: OrderDetail,
    item: OrderItem | None,
    stock: dict[str, Any] | None,
    reason: str,
    as_of: date,
) -> Proposal | NeedsInput:
    """Assess return/refund eligibility against the 7-day policy and current SKU stock.

    Rules aligned with `knowledge/policies/returns.md`, `refunds.md`, and `warranty.md`:
    - Only delivered orders with `delivered_at <= as_of` can enter return/refund flow.
    - The 7-day return window is inclusive of the delivery date: `(as_of - delivered_at).days + 1 <= 7`.
    - Damage excluded from warranty (`warranty#2`, `returns#3`) is not eligible.
    - Multi-item orders require selecting a concrete SKU belonging to the order.
    - If replacement stock for the same SKU > 0 -> propose `exchange` (`[returns#1]`);
      otherwise propose `refund` at original purchase price (`[returns#1]`, `[refunds#1]`).
    """
    if order.status != "delivered" or order.delivered_at is None:
        return NeedsInput(
            message=(
                f"Đơn {order.order_id} hiện chưa ở trạng thái đã giao nên chưa đủ điều kiện "
                "lập phiếu đổi/hoàn."
            ),
            missing_fields=["delivered_at"],
        )

    days_since_delivery = (as_of - order.delivered_at).days + 1
    if days_since_delivery < 1:
        return NeedsInput(
            message=(
                f"Ngày nhận ({order.delivered_at.isoformat()}) của đơn {order.order_id} "
                f"lớn hơn ngày tham chiếu ({as_of.isoformat()}), cần kiểm tra lại thông tin đơn."
            ),
            missing_fields=["delivered_at"],
        )

    if days_since_delivery > RETURN_WINDOW_DAYS:
        return NeedsInput(
            message=(
                f"Đơn {order.order_id} đã nhận ngày {order.delivered_at.isoformat()} "
                f"(ngày thứ {days_since_delivery}, quá hạn 7 ngày theo chính sách [returns#1], [returns#3])."
            ),
            missing_fields=["eligibility"],
        )

    cleaned_reason = reason.strip()
    if cleaned_reason and _is_excluded_reason(cleaned_reason):
        return NeedsInput(
            message=(
                f"Yêu cầu cho đơn {order.order_id} thuộc trường hợp loại trừ bảo hành "
                "(rơi vỡ, vào nước, tự ý tháo sửa hoặc nguồn điện sai quy cách) "
                "nên không đủ điều kiện đổi/hoàn trong 7 ngày [warranty#2] [returns#3]."
            ),
            missing_fields=["eligibility"],
        )

    if item is None:
        skus = ", ".join(entry.sku for entry in order.items)
        return NeedsInput(
            message=f"Đơn {order.order_id} có nhiều sản phẩm ({skus}). Bạn muốn đổi/hoàn SKU nào?",
            missing_fields=["sku"],
        )

    matching_items = [entry for entry in order.items if entry.sku == item.sku]
    if not matching_items:
        skus = ", ".join(entry.sku for entry in order.items)
        return NeedsInput(
            message=f"SKU {item.sku} không thuộc đơn {order.order_id} (gồm: {skus}). Bạn chọn lại SKU nhé.",
            missing_fields=["sku"],
        )

    if stock is None:
        return NeedsInput(
            message=f"Chưa có dữ liệu tồn kho cho SKU {item.sku}. Cần kiểm tra tồn kho trước khi đề xuất.",
            missing_fields=["stock"],
        )

    quantity = int(stock.get("quantity", 0))
    amount_vnd = item.unit_price_vnd * item.quantity
    if quantity > 0:
        return Proposal(
            action="exchange",
            order_id=order.order_id,
            sku=item.sku,
            amount_vnd=amount_vnd,
            reason=cleaned_reason or "Khách báo lỗi phần cứng trong 7 ngày.",
            citation_ids=["returns#1"],
        )

    return Proposal(
        action="refund",
        order_id=order.order_id,
        sku=item.sku,
        amount_vnd=amount_vnd,
        reason=cleaned_reason or "Lỗi phần cứng trong 7 ngày, SKU thay thế đã hết hàng.",
        citation_ids=["returns#1", "refunds#1"],
    )
