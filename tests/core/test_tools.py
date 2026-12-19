import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpdesk import tools


class LookupTests(unittest.TestCase):
    def test_tracks_order_without_exposing_customer_or_items(self):
        self.assertEqual(tools.track_order(" tm1001 "), {
            "ok": True,
            "data": {
                "order_id": "TM1001",
                "status": "in_transit",
                "estimated_delivery": "2026-12-16",
            },
        })
        self.assertIsNone(tools.track_order("TM1002")["data"]["estimated_delivery"])

    def test_checks_in_stock_and_sold_out_items(self):
        self.assertEqual(tools.check_stock(" lt01 "), {
            "ok": True,
            "data": {"sku": "LT01", "name": "Laptop CNTNUS Tech Gọn 14", "quantity": 4},
        })
        sold_out = tools.check_stock("LT02")
        self.assertTrue(sold_out["ok"])
        self.assertEqual(sold_out["data"]["quantity"], 0)

    def test_rejects_bad_codes_before_reading_data(self):
        with patch.object(Path, "read_text") as read_text:
            for lookup, code in ((tools.track_order, "TM12"), (tools.check_stock, ".env")):
                with self.subTest(tool=lookup.__name__):
                    result = lookup(code)
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["error"], "INVALID_INPUT")
                    self.assertTrue(result["hint"])
            read_text.assert_not_called()

    def test_returns_not_found_for_valid_unknown_codes(self):
        for lookup, code in ((tools.track_order, "TM9999"), (tools.check_stock, "PC99")):
            with self.subTest(tool=lookup.__name__):
                result = lookup(code)
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], "NOT_FOUND")
                self.assertTrue(result["hint"])

    def test_rejects_missing_and_malformed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            bad_path = Path(directory) / "bad.json"
            with patch.multiple(tools, ORDERS_PATH=bad_path, INVENTORY_PATH=bad_path):
                self.assertEqual(tools.track_order("TM1001")["error"], "DATA_ERROR")
                self.assertEqual(tools.check_stock("LT01")["error"], "DATA_ERROR")
                bad_path.write_text("{broken JSON", encoding="utf-8")
                self.assertEqual(tools.track_order("TM1001")["error"], "DATA_ERROR")
                self.assertEqual(tools.check_stock("LT01")["error"], "DATA_ERROR")

    def test_rejects_invalid_data_fields_and_duplicate_order_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            bad_stock = Path(directory) / "inventory.json"
            bad_stock.write_text('[{"sku":"LT01","name":"Laptop","quantity":-1}]', encoding="utf-8")
            with patch.object(tools, "INVENTORY_PATH", bad_stock):
                self.assertEqual(tools.check_stock("LT01")["error"], "DATA_ERROR")

            order = {"order_id": "TM1001", "status": "in_transit", "estimated_delivery": None}
            bad_orders = Path(directory) / "orders.json"
            bad_orders.write_text(json.dumps([order, order]), encoding="utf-8")
            with patch.object(tools, "ORDERS_PATH", bad_orders):
                self.assertEqual(tools.track_order("TM1001")["error"], "DATA_ERROR")

    def test_exposes_two_tool_contracts(self):
        self.assertEqual(set(tools.TOOLS), {"track_order", "check_stock"})
        self.assertEqual(set(tools.TOOL_SCHEMAS), set(tools.TOOLS))
        for name, field in (("track_order", "order_id"), ("check_stock", "sku")):
            with self.subTest(tool=name):
                contract = tools.TOOL_SCHEMAS[name]["function"]
                self.assertEqual(contract["name"], name)
                self.assertTrue(contract["description"])
                self.assertEqual(contract["parameters"]["required"], [field])
                self.assertTrue(contract["parameters"]["properties"][field]["examples"])
                self.assertFalse(contract["parameters"]["additionalProperties"])

    def test_fixtures_have_unique_ids_and_lookups_leave_files_unchanged(self):
        orders_bytes = tools.ORDERS_PATH.read_bytes()
        stock_bytes = tools.INVENTORY_PATH.read_bytes()
        orders = json.loads(orders_bytes)
        stock = json.loads(stock_bytes)
        skus = {product["sku"] for product in stock}
        self.assertEqual(len(orders), 20)
        self.assertEqual(len({order["order_id"] for order in orders}), len(orders))
        self.assertEqual(len(skus), 10)
        self.assertEqual(len(stock), len(skus))
        for order in orders:
            self.assertTrue(tools.track_order(order["order_id"])["ok"])
            for item in order["items"]:
                self.assertIn(item["sku"], skus)
        for sku in skus:
            self.assertTrue(tools.check_stock(sku)["ok"])
        self.assertEqual(tools.ORDERS_PATH.read_bytes(), orders_bytes)
        self.assertEqual(tools.INVENTORY_PATH.read_bytes(), stock_bytes)
