"""Data integrity and fixture invariance tests for Person B (B1.1, B1.3)."""

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from helpdesk.store import reset_demo_db

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
AS_OF = date(2026, 12, 15)


class TestFixtureData(unittest.TestCase):
    def setUp(self):
        self.customers = json.loads((DATA_DIR / "customers.json").read_text(encoding="utf-8-sig"))
        self.orders = json.loads((DATA_DIR / "orders.json").read_text(encoding="utf-8-sig"))
        self.inventory = json.loads((DATA_DIR / "inventory.json").read_text(encoding="utf-8-sig"))

    def test_customers_have_expected_ids_and_fake_phones(self):
        self.assertEqual(len(self.customers), 18)
        self.assertEqual(
            {c["customer_id"] for c in self.customers},
            {f"KH{i:03d}" for i in range(1, 19)},
        )
        self.assertEqual(len({c["phone_no"] for c in self.customers}), 18)
        self.assertTrue(all(c["phone_no"].startswith("00000000") for c in self.customers))

    def test_orders_and_inventory_counts_and_uniqueness(self):
        self.assertGreaterEqual(len(self.orders), 20)
        self.assertGreaterEqual(len(self.inventory), 10)
        self.assertEqual(len({o["order_id"] for o in self.orders}), len(self.orders))
        self.assertEqual(len({p["sku"] for p in self.inventory}), len(self.inventory))

    def test_foreign_keys_customer_and_sku_all_exist(self):
        customer_ids = {c["customer_id"] for c in self.customers}
        skus = {p["sku"] for p in self.inventory}
        for order in self.orders:
            self.assertIn(order["customer_id"], customer_ids)
            self.assertGreaterEqual(len(order["items"]), 1)
            for item in order["items"]:
                self.assertIn(item["sku"], skus)
                self.assertGreaterEqual(item["quantity"], 1)
                self.assertGreaterEqual(item["unit_price_vnd"], 0)

    def test_section_3_3_canonical_scenarios(self):
        by_order = {o["order_id"]: o for o in self.orders}
        by_sku = {p["sku"]: p for p in self.inventory}

        # TM1001: KH001 in_transit ETA 2026-12-16; LT01 qty 4
        self.assertEqual(by_order["TM1001"]["customer_id"], "KH001")
        self.assertEqual(by_order["TM1001"]["status"], "in_transit")
        self.assertEqual(by_order["TM1001"]["estimated_delivery"], "2026-12-16")
        self.assertEqual(by_sku["LT01"]["quantity"], 4)

        # TM1003: KH003 delivered, LT02 out of stock, price 12,990,000
        self.assertEqual(by_order["TM1003"]["customer_id"], "KH003")
        self.assertEqual(by_order["TM1003"]["status"], "delivered")
        self.assertEqual(by_order["TM1003"]["items"][0]["sku"], "LT02")
        self.assertEqual(by_order["TM1003"]["items"][0]["unit_price_vnd"], 12_990_000)
        self.assertEqual(by_sku["LT02"]["quantity"], 0)

        # TM1004 (delivered 09/12 -> day 7 inclusive on 15/12) vs TM1008 (08/12 -> day 8)
        d_1004 = date.fromisoformat(by_order["TM1004"]["delivered_at"])
        d_1008 = date.fromisoformat(by_order["TM1008"]["delivered_at"])
        self.assertEqual((AS_OF - d_1004).days + 1, 7)
        self.assertEqual((AS_OF - d_1008).days + 1, 8)

        # TM1015: KH014 delivered, LT01 in stock
        self.assertEqual(by_order["TM1015"]["customer_id"], "KH014")
        self.assertEqual(by_order["TM1015"]["status"], "delivered")
        self.assertEqual(by_order["TM1015"]["items"][0]["sku"], "LT01")

        # TM1020: 2 SKUs
        self.assertEqual(len(by_order["TM1020"]["items"]), 2)

    def test_reset_demo_db_leaves_source_json_unchanged(self):
        files = [DATA_DIR / "customers.json", DATA_DIR / "orders.json", DATA_DIR / "inventory.json"]
        before = {p: p.read_bytes() for p in files}
        with tempfile.TemporaryDirectory() as td:
            db = reset_demo_db(Path(td) / "demo.sqlite3", DATA_DIR)
            self.assertTrue(db.exists())
        after = {p: p.read_bytes() for p in files}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
