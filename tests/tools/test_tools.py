"""Read tool contracts, ownership checks, and Tool Schema verification (B2.1, B2.2)."""

from pathlib import Path
import tempfile
import unittest

from helpdesk.store import reset_demo_db
from helpdesk import tools


class ReadToolAndContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "demo.sqlite3"
        reset_demo_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_track_order_stays_public_without_customer_or_items(self):
        res = tools.track_order(" tm1001 ", db_path=self.db)
        self.assertEqual(
            res,
            {
                "ok": True,
                "data": {
                    "order_id": "TM1001",
                    "status": "in_transit",
                    "estimated_delivery": "2026-12-16",
                },
            },
        )
        # Also verify JSON read-only mode matches PoC exactly.
        self.assertEqual(tools.track_order("TM1001"), res)

    def test_check_stock_lt01_and_lt02(self):
        lt01 = tools.check_stock(" lt01 ", db_path=self.db)
        self.assertTrue(lt01["ok"])
        self.assertEqual(lt01["data"]["quantity"], 4)

        lt02 = tools.check_stock("LT02", db_path=self.db)
        self.assertTrue(lt02["ok"])
        self.assertEqual(lt02["data"]["quantity"], 0)

    def test_get_order_detail_owner_ok_other_customer_forbidden(self):
        ok_res = tools.get_order_detail("tm1003", "KH003", db_path=self.db)
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["data"]["delivered_at"], "2026-12-12")
        self.assertEqual(
            ok_res["data"]["items"],
            [{"sku": "LT02", "quantity": 1, "unit_price_vnd": 12_990_000}],
        )

        denied = tools.get_order_detail("TM1003", "KH001", db_path=self.db)
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error"], "FORBIDDEN")
        self.assertTrue(denied["hint"])

        missing = tools.get_order_detail("TM9999", "KH003", db_path=self.db)
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"], "NOT_FOUND")

    def test_tool_schemas_have_four_contract_parts_and_no_level3_tools(self):
        expected_tools = {"track_order", "check_stock", "get_order_detail", "create_ticket"}
        self.assertEqual(set(tools.TOOLS), expected_tools)
        self.assertEqual(set(tools.TOOL_SCHEMAS), expected_tools)
        self.assertNotIn("commit_return", tools.TOOLS)
        self.assertNotIn("commit_refund", tools.TOOLS)
        self.assertFalse(hasattr(tools, "commit_return"))
        self.assertFalse(hasattr(tools, "commit_refund"))

        for name in expected_tools:
            with self.subTest(tool=name):
                fn = tools.TOOL_SCHEMAS[name]["function"]
                self.assertEqual(fn["name"], name)
                self.assertTrue(fn["description"])
                self.assertTrue(fn["when_to_use"])
                self.assertIn("properties", fn["parameters"])
                self.assertIn("required", fn["parameters"])
                self.assertIsInstance(fn["example"], dict)


if __name__ == "__main__":
    unittest.main()
