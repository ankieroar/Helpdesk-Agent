"""MCP stdio server/client contract and failure-mode tests (B5.1)."""

import importlib.util
import inspect
import sys
import unittest

from helpdesk.mcp_server import client as mcp_client
from helpdesk.mcp_server import server as mcp_server
from helpdesk.tools import track_order as local_track_order


class MCPContractTests(unittest.TestCase):
    def test_client_has_no_local_fallback(self):
        source = inspect.getsource(mcp_client)
        self.assertIn("MCP_UNAVAILABLE", source)
        self.assertNotIn("from helpdesk.tools import", source)
        self.assertNotIn("import helpdesk.tools", source)

    def test_server_exposes_factory_and_runner(self):
        self.assertTrue(callable(mcp_server.create_server))
        self.assertTrue(callable(mcp_server.run_server))

    def test_disconnected_or_broken_server_returns_mcp_unavailable(self):
        res = mcp_client.track_order_via_mcp(
            "TM1001",
            command=sys.executable,
            args=["-c", "import sys; sys.exit(1)"],
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "MCP_UNAVAILABLE")
        self.assertEqual(res["transport"], "mcp")
        self.assertTrue(res["hint"])

    @unittest.skipUnless(importlib.util.find_spec("mcp") is not None, "mcp package not installed in current Python")
    def test_live_stdio_mcp_matches_local_track_order(self):
        expected = local_track_order("TM1001")
        actual = mcp_client.track_order_via_mcp("TM1001")
        self.assertTrue(actual["ok"])
        self.assertEqual(actual["transport"], "mcp")
        self.assertEqual(actual["data"], expected["data"])


if __name__ == "__main__":
    unittest.main()
