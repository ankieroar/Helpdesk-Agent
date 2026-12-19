"""Ticket tool contract & idempotency tests (B1.2, B2.2).

Always operates on an isolated temporary SQLite DB; never mutates data/*.json.
"""

from pathlib import Path
import tempfile
import unittest

from helpdesk.store import open_db, reset_demo_db
from helpdesk.tools import create_ticket


class TicketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "demo.sqlite3"
        reset_demo_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_draft_and_idempotency(self):
        args = dict(
            kind="refund",
            customer_id="KH003",
            order_id="TM1003",
            sku="LT02",
            amount_vnd=12_990_000,
            summary="Lỗi phần cứng màn hình",
            evidence=[{"order_id": "TM1003", "sku": "LT02", "stock": 0}],
            idempotency_key="refund:KH003:TM1003:LT02",
            db_path=self.db,
        )
        first = create_ticket(**args)
        second = create_ticket(**args)
        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertEqual(first["data"]["ticket_id"], "T001")
        self.assertEqual(first["data"]["status"], "draft")
        self.assertFalse(first["data"]["duplicate"])
        self.assertEqual(second["data"]["ticket_id"], first["data"]["ticket_id"])
        self.assertTrue(second["data"]["duplicate"])

        with open_db(self.db) as conn:
            count = conn.execute("SELECT COUNT(*) AS n FROM tickets").fetchone()["n"]
        self.assertEqual(count, 1)

    def test_return_and_refund_require_order_id(self):
        for kind in ("return", "refund"):
            with self.subTest(kind=kind):
                res = create_ticket(
                    kind=kind,
                    customer_id="KH003",
                    summary="Yêu cầu thiếu mã đơn",
                    evidence="Mô tả",
                    idempotency_key=f"missing-{kind}",
                    db_path=self.db,
                )
                self.assertFalse(res["ok"])
                self.assertEqual(res["error"], "MISSING_ORDER_ID")
                self.assertTrue(res["hint"])

    def test_support_does_not_require_order_id(self):
        res = create_ticket(
            kind="support",
            customer_id="KH001",
            summary="Chuyển nhân viên kiểm tra chính sách",
            evidence="Không đủ nguồn RAG",
            idempotency_key="support-1",
            db_path=self.db,
        )
        self.assertTrue(res["ok"])
        self.assertIsNone(res["data"]["order_id"])
        self.assertEqual(res["data"]["status"], "open")

    def test_rejects_wrong_owner_and_invalid_kind(self):
        wrong_owner = create_ticket(
            kind="refund",
            customer_id="KH001",
            order_id="TM1003",
            summary="Xin hoàn đơn người khác",
            idempotency_key="wrong-owner",
            db_path=self.db,
        )
        self.assertFalse(wrong_owner["ok"])
        self.assertEqual(wrong_owner["error"], "FORBIDDEN")

        bad_kind = create_ticket(
            kind="delete_all",
            customer_id="KH001",
            summary="bad",
            db_path=self.db,
        )
        self.assertFalse(bad_kind["ok"])
        self.assertEqual(bad_kind["error"], "INVALID_KIND")


if __name__ == "__main__":
    unittest.main()
