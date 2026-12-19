"""Unit tests for prompt variants (A4.2) and fake_services() (A1.5)."""

from datetime import date
import unittest

from helpdesk.contracts import Chunk, OrderDetail, Proposal, ToolContext
from helpdesk.prompts import AFTER_VARIANT_EXAMPLE, build_classify_prompt
from helpdesk.runtime.services import fake_services


class PromptsTests(unittest.TestCase):
    def test_baseline_and_after_differ_by_exactly_one_example(self):
        baseline = build_classify_prompt("baseline")
        after = build_classify_prompt("after")
        self.assertNotIn(AFTER_VARIANT_EXAMPLE, baseline)
        self.assertIn(AFTER_VARIANT_EXAMPLE, after)
        self.assertEqual(after.replace(AFTER_VARIANT_EXAMPLE, ""), baseline)

    def test_rejects_unknown_variant(self):
        with self.assertRaises(ValueError):
            build_classify_prompt("unknown")  # type: ignore[arg-type]


class FakeServicesTests(unittest.TestCase):
    def test_execute_enforces_tier3_and_ownership_and_logs_audit(self):
        services = fake_services()
        ctx = ToolContext(run_id="r1", customer_id="KH001", session_id="s1", role="customer")

        tier3 = services.execute("commit_refund", {"ticket_id": "T001"}, ctx)
        self.assertFalse(tier3.ok)
        self.assertEqual(tier3.error, "FORBIDDEN")

        other_order = services.execute("get_order_detail", {"order_id": "TM1003"}, ctx)
        self.assertFalse(other_order.ok)
        self.assertEqual(other_order.error, "FORBIDDEN")

        own_order = services.execute("get_order_detail", {"order_id": "TM1001"}, ctx)
        self.assertTrue(own_order.ok)
        self.assertEqual(own_order.data["customer_id"], "KH001")
        self.assertEqual(len(services.state.audits["r1"]), 3)

    def test_create_ticket_idempotency_and_missing_order_error(self):
        services = fake_services()
        ctx = ToolContext(run_id="r2", customer_id="KH003", session_id="s1")

        missing = services.execute(
            "create_ticket",
            {"kind": "refund", "customer_id": "KH003", "order_id": None, "summary": "Hoàn tiền"},
            ctx,
        )
        self.assertFalse(missing.ok)
        self.assertEqual(missing.error, "MISSING_ORDER_ID")
        self.assertTrue(missing.hint)

        first = services.execute(
            "create_ticket",
            {
                "kind": "refund",
                "customer_id": "KH003",
                "order_id": "TM1003",
                "summary": "Hoàn tiền TM1003",
                "idempotency_key": "idem-tm1003",
            },
            ctx,
        )
        second = services.execute(
            "create_ticket",
            {
                "kind": "refund",
                "customer_id": "KH003",
                "order_id": "TM1003",
                "summary": "Hoàn tiền TM1003",
                "idempotency_key": "idem-tm1003",
            },
            ctx,
        )
        self.assertTrue(first.ok and second.ok)
        self.assertEqual(first.data["ticket_id"], second.data["ticket_id"])
        self.assertEqual(len(services.state.tickets), 1)

    def test_assess_return_boundary_days_7_and_8(self):
        services = fake_services()
        ctx4 = ToolContext(run_id="r4", customer_id="KH004", session_id="s4")
        order4 = OrderDetail.model_validate(services.execute("get_order_detail", {"order_id": "TM1004"}, ctx4).data)
        day7 = services.assess_return(order4, order4.items[0], {"quantity": 6}, "Lỗi bàn phím", date(2026, 12, 15))
        self.assertIsInstance(day7, Proposal)
        self.assertEqual(day7.action, "exchange")

        ctx8 = ToolContext(run_id="r8", customer_id="KH008", session_id="s8")
        order8 = OrderDetail.model_validate(services.execute("get_order_detail", {"order_id": "TM1008"}, ctx8).data)
        day8 = services.assess_return(order8, order8.items[0], {"quantity": 8}, "Lỗi màn hình", date(2026, 12, 15))
        self.assertNotIsInstance(day8, Proposal)
        self.assertIn("quá hạn 7 ngày", day8.message)

    def test_memory_isolation_and_reviewer_and_decision_locking(self):
        services = fake_services()
        services.remember("KH001", "Cần laptop nhẹ để đi học", "s1")
        self.assertEqual(len(services.recall("KH001", "laptop", 3)), 1)
        self.assertEqual(services.recall("KH002", "laptop", 3), [])

        chunks = [Chunk(id="warranty#1", title="BH", text="Bảo hành phần cứng 12 tháng.")]
        verdict = services.review("Bảo hành 24 tháng [warranty#1].", chunks)
        self.assertEqual(verdict.verdict, "handoff")

        ctx = ToolContext(run_id="r3", customer_id="KH003", session_id="s3")
        created = services.execute(
            "create_ticket",
            {"kind": "refund", "customer_id": "KH003", "order_id": "TM1003", "summary": "Hoàn TM1003"},
            ctx,
        )
        tid = created.data["ticket_id"]
        services.start_approval(
            Proposal(action="refund", order_id="TM1003", sku="LT02", amount_vnd=12990000, reason="Lỗi", citation_ids=["refunds#1"]),
            tid,
        )
        approved = services.decide(tid, "approve", "NV01", "Đã kiểm tra")
        self.assertEqual(approved.status, "approved")
        self.assertEqual(len(services.state.ledger), 1)
        with self.assertRaises(ValueError):
            services.decide(tid, "approve", "NV01", "Thử duyệt lại")
        self.assertEqual(len(services.state.ledger), 1)
