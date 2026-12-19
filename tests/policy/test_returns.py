"""Unit tests for assess_return() policy & boundary logic (C2.4, C3.2, C4.1)."""

from datetime import date
import unittest

from pydantic import TypeAdapter

from helpdesk.agent import chat
from helpdesk.config import AS_OF, DATA_DIR
from helpdesk.contracts import ChatRequest, NeedsInput, OrderDetail, OrderItem, Proposal
from helpdesk.returns import assess_return
from helpdesk.runtime.services import fake_services

_ORDERS_ADAPTER = TypeAdapter(list[OrderDetail])


def _load_orders() -> dict[str, OrderDetail]:
    raw = (DATA_DIR / "orders.json").read_text(encoding="utf-8-sig")
    return {order.order_id: order for order in _ORDERS_ADAPTER.validate_json(raw)}


class AssessReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.orders = _load_orders()

    def test_tm1004_day_7_boundary_is_eligible_for_exchange(self) -> None:
        order = self.orders["TM1004"]  # delivered 2026-12-09; AS_OF 2026-12-15 => day 7
        result = assess_return(
            order,
            order.items[0],
            {"sku": "LT03", "quantity": 6},
            "Bàn phím bị liệt vài phím",
            AS_OF,
        )
        self.assertIsInstance(result, Proposal)
        assert isinstance(result, Proposal)
        self.assertEqual(result.action, "exchange")
        self.assertEqual(result.order_id, "TM1004")
        self.assertEqual(result.sku, "LT03")
        self.assertEqual(result.amount_vnd, 18490000)
        self.assertIn("returns#1", result.citation_ids)

    def test_tm1008_day_8_boundary_is_expired(self) -> None:
        order = self.orders["TM1008"]  # delivered 2026-12-08; AS_OF 2026-12-15 => day 8
        result = assess_return(
            order,
            order.items[0],
            {"sku": "LT05", "quantity": 8},
            "Máy lỗi màn hình",
            AS_OF,
        )
        self.assertIsInstance(result, NeedsInput)
        assert isinstance(result, NeedsInput)
        self.assertIn("quá hạn 7 ngày", result.message)
        self.assertIn("returns#1", result.message)
        self.assertIn("eligibility", result.missing_fields)

    def test_tm1003_out_of_stock_proposes_refund_at_purchase_price(self) -> None:
        order = self.orders["TM1003"]  # delivered 2026-12-12, LT02 12.990.000
        result = assess_return(
            order,
            order.items[0],
            {"sku": "LT02", "quantity": 0},
            "Laptop bị lỗi màn hình",
            AS_OF,
        )
        self.assertIsInstance(result, Proposal)
        assert isinstance(result, Proposal)
        self.assertEqual(result.action, "refund")
        self.assertEqual(result.order_id, "TM1003")
        self.assertEqual(result.sku, "LT02")
        self.assertEqual(result.amount_vnd, 12990000)
        self.assertEqual(result.citation_ids, ["returns#1", "refunds#1"])

    def test_tm1015_in_stock_proposes_exchange(self) -> None:
        order = self.orders["TM1015"]  # delivered 2026-12-13, LT01 15.990.000
        result = assess_return(
            order,
            order.items[0],
            {"sku": "LT01", "quantity": 4},
            "Laptop lỗi phần cứng",
            AS_OF,
        )
        self.assertIsInstance(result, Proposal)
        assert isinstance(result, Proposal)
        self.assertEqual(result.action, "exchange")
        self.assertEqual(result.order_id, "TM1015")
        self.assertEqual(result.sku, "LT01")
        self.assertEqual(result.amount_vnd, 15990000)
        self.assertEqual(result.citation_ids, ["returns#1"])

    def test_tm1020_multi_sku_without_selected_item_asks_for_sku(self) -> None:
        order = self.orders["TM1020"]  # LT02 + LT05
        result = assess_return(order, None, None, "Máy bị lỗi, muốn đổi", AS_OF)
        self.assertIsInstance(result, NeedsInput)
        assert isinstance(result, NeedsInput)
        self.assertIn("LT02", result.message)
        self.assertIn("LT05", result.message)
        self.assertEqual(result.missing_fields, ["sku"])

    def test_tm1020_with_selected_sku_assesses_stock_per_item(self) -> None:
        order = self.orders["TM1020"]
        lt02 = order.items[0]
        lt05 = order.items[1]

        res_lt02 = assess_return(order, lt02, {"sku": "LT02", "quantity": 0}, "Lỗi màn hình", AS_OF)
        self.assertIsInstance(res_lt02, Proposal)
        assert isinstance(res_lt02, Proposal)
        self.assertEqual(res_lt02.action, "refund")
        self.assertEqual(res_lt02.amount_vnd, 12990000)

        res_lt05 = assess_return(order, lt05, {"sku": "LT05", "quantity": 8}, "Lỗi bàn phím", AS_OF)
        self.assertIsInstance(res_lt05, Proposal)
        assert isinstance(res_lt05, Proposal)
        self.assertEqual(res_lt05.action, "exchange")
        self.assertEqual(res_lt05.amount_vnd, 13990000)

    def test_undelivered_or_cancelled_order_cannot_be_returned(self) -> None:
        for order_id in ("TM1001", "TM1002", "TM1011"):
            with self.subTest(order_id=order_id):
                order = self.orders[order_id]
                result = assess_return(
                    order,
                    order.items[0],
                    {"sku": order.items[0].sku, "quantity": 4},
                    "Muốn đổi máy",
                    AS_OF,
                )
                self.assertIsInstance(result, NeedsInput)
                assert isinstance(result, NeedsInput)
                self.assertIn("delivered_at", result.missing_fields)

    def test_excluded_damage_reason_is_rejected_with_policy_citation(self) -> None:
        order = self.orders["TM1015"]
        for reason in ("Máy bị rơi vỡ màn hình", "Máy bị vào nước", "Mình tự ý tháo sửa RAM"):
            with self.subTest(reason=reason):
                result = assess_return(
                    order,
                    order.items[0],
                    {"sku": "LT01", "quantity": 4},
                    reason,
                    AS_OF,
                )
                self.assertIsInstance(result, NeedsInput)
                assert isinstance(result, NeedsInput)
                self.assertIn("warranty#2", result.message)
                self.assertIn("returns#3", result.message)
                self.assertIn("eligibility", result.missing_fields)

    def test_missing_stock_or_unknown_sku_or_future_delivery_returns_needs_input(self) -> None:
        order = self.orders["TM1015"]
        no_stock = assess_return(order, order.items[0], None, "Lỗi nguồn", AS_OF)
        self.assertIsInstance(no_stock, NeedsInput)
        assert isinstance(no_stock, NeedsInput)
        self.assertIn("stock", no_stock.missing_fields)

        foreign_item = OrderItem(sku="PC04", quantity=1, unit_price_vnd=21990000)
        wrong_item = assess_return(order, foreign_item, {"sku": "PC04", "quantity": 2}, "Lỗi", AS_OF)
        self.assertIsInstance(wrong_item, NeedsInput)
        assert isinstance(wrong_item, NeedsInput)
        self.assertIn("sku", wrong_item.missing_fields)

        early_as_of = assess_return(order, order.items[0], {"sku": "LT01", "quantity": 4}, "Lỗi", date(2026, 12, 12))
        self.assertIsInstance(early_as_of, NeedsInput)
        assert isinstance(early_as_of, NeedsInput)
        self.assertIn("delivered_at", early_as_of.missing_fields)

    def test_chat_wiring_with_real_assess_return_handles_day_7_and_day_8(self) -> None:
        services = fake_services()
        services.assess_return = assess_return

        day7 = chat(
            ChatRequest(
                customer_id="KH004",
                session_id="s4",
                question="Laptop đơn TM1004 bị lỗi bàn phím, mình muốn đổi máy.",
            ),
            services,
        )
        self.assertEqual(day7.status, "pending_approval")
        self.assertIsNotNone(day7.ticket_id)
        self.assertIn("LT03", day7.answer)

        day8 = chat(
            ChatRequest(
                customer_id="KH008",
                session_id="s8",
                question="Laptop đơn TM1008 bị lỗi màn hình, mình muốn đổi máy.",
            ),
            services,
        )
        self.assertEqual(day8.status, "needs_input")
        self.assertIsNone(day8.ticket_id)
        self.assertIn("quá hạn 7 ngày", day8.answer)


if __name__ == "__main__":
    unittest.main()
