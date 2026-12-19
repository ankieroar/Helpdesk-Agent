"""Tests for evals/db_checks.py (B4.2)."""

from pathlib import Path
import tempfile
import unittest

from evals.db_checks import check_c02, check_c06, check_c07, check_db_state, snapshot
from helpdesk.store import SQLiteTicketStore, reset_demo_db


class DBChecksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "demo.sqlite3"
        reset_demo_db(self.db)
        self.store = SQLiteTicketStore(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_c02_lt02_out_of_stock(self):
        res = check_c02(self.db)
        self.assertTrue(res["ok"])
        self.assertEqual(res["quantity"], 0)
        self.assertTrue(check_db_state(self.db, "c02")["ok"])

    def test_c06_reject_keeps_ledger_and_stock(self):
        before = snapshot(self.db)
        tid = self.store.create_or_get_ticket_for_proposal(
            {
                "action": "exchange",
                "order_id": "TM1015",
                "sku": "LT01",
                "amount_vnd": 15_990_000,
                "reason": "Lỗi phần cứng",
                "citation_ids": ["returns#1"],
            }
        )
        self.store.save_decision(tid, "rejected", "NV01", "Từ chối")
        after = snapshot(self.db)
        res = check_c06(before, after)
        self.assertTrue(res["ok"])
        self.assertEqual(res["ledger_delta"], 0)
        self.assertTrue(check_db_state(self.db, "c06", before=before)["ok"])

    def test_c07_approve_refund_writes_single_ledger_entry(self):
        before = snapshot(self.db)
        prop = {
            "action": "refund",
            "order_id": "TM1003",
            "sku": "LT02",
            "amount_vnd": 12_990_000,
            "reason": "LT02 hết hàng",
            "citation_ids": ["returns#1", "refunds#1"],
        }
        tid = self.store.create_or_get_ticket_for_proposal(prop)
        self.store.commit_transaction(tid, prop, approved_by="NV01")
        after = snapshot(self.db)
        res = check_c07(before, after)
        self.assertTrue(res["ok"])
        self.assertEqual(res["ledger_delta"], 1)
        self.assertEqual(res["ledger_entry"]["amount_vnd"], 12_990_000)
        self.assertTrue(check_db_state(self.db, "c07", before=before)["ok"])


if __name__ == "__main__":
    unittest.main()
