"""Return/refund eligibility assessment against policy and stock. Owned by C (C3.2)."""

from datetime import date
from typing import Any

from .contracts import NeedsInput, OrderDetail, OrderItem, Proposal


def assess_return(
    order: OrderDetail,
    item: OrderItem | None,
    stock: dict[str, Any] | None,
    reason: str,
    as_of: date,
) -> Proposal | NeedsInput:
    raise NotImplementedError("C3.2: implement assess_return in helpdesk/returns.py")
