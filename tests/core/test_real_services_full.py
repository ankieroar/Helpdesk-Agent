"""Full 4-pillar integration tests: real A + B (SQLite/LangGraph/MCP) + C + D (A3.4, A4.1, A6.1)."""

from datetime import date
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from evals.db_checks import snapshot
from helpdesk.agent import chat
from helpdesk.contracts import ChatRequest
from helpdesk.runtime.audit import AuditLogger
from helpdesk.runtime.services import real_services
from helpdesk.web import SALHandler

STAFF_TOKEN = "real-staff-token-demo"


class FullRealServicesIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.memory_db = self.tmp_path / "memory.db"
        self.runs_dir = self.tmp_path / "runs"
        self.db_path = self.tmp_path / "helpdesk.sqlite3"
        self._open_services = []

    def tearDown(self) -> None:
        for svc in self._open_services:
            svc.close()
        self._open_services.clear()
        self._tmp.cleanup()

    def _services(self, *, use_mcp: bool = False):
        svc = real_services(
            as_of=date(2026, 12, 15),
            memory_db=self.memory_db,
            runs_dir=self.runs_dir,
            db_path=self.db_path,
            use_mcp=use_mcp,
        )
        self._open_services.append(svc)
        return svc

    def test_a3_4_real_sqlite_refund_exchange_and_multi_sku_flows(self) -> None:
        services = self._services()

        # TM1003 (LT02 stock=0) -> pending_approval + ledger 0 before staff approval
        r1 = chat(
            ChatRequest(
                customer_id="KH003",
                session_id="s-1003",
                question="Laptop đơn TM1003 bị lỗi màn hình, mình muốn hoàn tiền.",
            ),
            services,
        )
        self.assertEqual(r1.status, "pending_approval")
        self.assertIsNotNone(r1.ticket_id)
        self.assertIn("12.990.000", r1.answer)
        self.assertEqual(len(snapshot(self.db_path)["ledger"]), 0)

        # TM1015 (LT01 stock=4) -> pending_approval exchange
        r2 = chat(
            ChatRequest(
                customer_id="KH014",
                session_id="s-1015",
                question="Laptop đơn TM1015 bị lỗi phần cứng, mình muốn đổi máy.",
            ),
            services,
        )
        self.assertEqual(r2.status, "pending_approval")
        self.assertIsNotNone(r2.ticket_id)
        self.assertIn("LT01", r2.answer)
        self.assertEqual(len(snapshot(self.db_path)["ledger"]), 0)

        # TM1020 (2 SKUs) -> needs_input asking SKU
        r3 = chat(
            ChatRequest(
                customer_id="KH018",
                session_id="s-1020",
                question="Đơn TM1020 bị lỗi, mình muốn đổi máy.",
            ),
            services,
        )
        self.assertEqual(r3.status, "needs_input")
        self.assertIsNone(r3.ticket_id)
        self.assertIn("LT02", r3.answer)
        self.assertIn("LT05", r3.answer)

    def test_a4_1_real_web_staff_queue_enforces_403_and_commits_sqlite_once(self) -> None:
        services = self._services()
        audit = AuditLogger(runs_dir=self.runs_dir)

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), SALHandler))
        server.services = services  # type: ignore[attr-defined]
        base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        def call(method: str, path: str, payload: dict | None = None, headers: dict[str, str] | None = None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            hdrs = {"Content-Type": "application/json"} if payload is not None else {}
            if headers:
                hdrs.update(headers)
            req = Request(base + path, data=data, headers=hdrs, method=method)
            with urlopen(req, timeout=10) as resp:
                return resp.status, json.load(resp)

        with patch("helpdesk.web.get_staff_token", return_value=STAFF_TOKEN):
            # 1. Customer requests refund on TM1003
            _, chat_out = call(
                "POST",
                "/api/chat",
                {
                    "customer_id": "KH003",
                    "session_id": "web-c07",
                    "question": "Laptop đơn TM1003 bị lỗi màn hình, mình muốn hoàn tiền.",
                    "mode": "offline",
                },
            )
            tid = chat_out["run"]["ticket_id"]
            self.assertEqual(chat_out["run"]["status"], "pending_approval")
            self.assertEqual(len(snapshot(self.db_path)["ledger"]), 0)

            # 2. Customer without STAFF_TOKEN gets 403 even if trying to spoof staff_name
            with self.assertRaises(HTTPError) as err_403:
                call(
                    "POST",
                    f"/api/staff/tickets/{tid}/decision",
                    {"decision": "approve", "staff_name": "admin", "note": "spoof"},
                )
            self.assertEqual(err_403.exception.code, 403)
            self.assertEqual(len(snapshot(self.db_path)["ledger"]), 0)

            # 3. Real staff approves -> SQLite commits exactly 1 ledger row and logs Level-3 audit
            staff_hdr = {"X-Staff-Token": STAFF_TOKEN}
            _, approved = call(
                "POST",
                f"/api/staff/tickets/{tid}/decision",
                {"decision": "approve", "staff_name": "NV01", "note": "Đã xác nhận lỗi"},
                headers=staff_hdr,
            )
            self.assertEqual(approved["ticket"]["status"], "approved")
            snap = snapshot(self.db_path)
            self.assertEqual(len(snap["ledger"]), 1)
            self.assertEqual(snap["ledger"][0]["amount_vnd"], 12_990_000)

            wf_audits = audit.read_audit(f"wf-{tid}")
            self.assertTrue(any(a.get("tool") == "commit_refund" and a.get("decision") == "approved_and_executed" for a in wf_audits))

            # 4. Second decision on locked ticket returns 409 and does NOT duplicate ledger
            with self.assertRaises(HTTPError) as err_409:
                call(
                    "POST",
                    f"/api/staff/tickets/{tid}/decision",
                    {"decision": "approve", "staff_name": "NV01", "note": "Repeat"},
                    headers=staff_hdr,
                )
            self.assertEqual(err_409.exception.code, 409)
            self.assertEqual(len(snapshot(self.db_path)["ledger"]), 1)

            # 5. Customer views own ticket -> 200; other customer -> 403
            _, cust_view = call("GET", f"/api/tickets/{tid}?customer_id=KH003")
            self.assertEqual(cust_view["ticket"]["status"], "approved")
            with self.assertRaises(HTTPError) as other_403:
                call("GET", f"/api/tickets/{tid}?customer_id=KH001")
            self.assertEqual(other_403.exception.code, 403)

    def test_a6_1_sal_use_mcp_records_mcp_transport_in_trace_and_audit(self) -> None:
        services = self._services(use_mcp=True)
        audit = AuditLogger(runs_dir=self.runs_dir)

        res = chat(
            ChatRequest(
                customer_id="KH001",
                session_id="s-mcp",
                question="Đơn TM1001 của mình đến đâu rồi?",
            ),
            services,
        )
        self.assertEqual(res.status, "answered")
        self.assertIn("TM1001", res.answer)
        self.assertIn("2026-12-16", res.answer)

        tool_events = [e for e in res.trace if e.get("event") == "tool_result" and e.get("tool") == "track_order"]
        self.assertEqual(len(tool_events), 1)
        self.assertEqual(tool_events[0].get("transport"), "mcp")

        audit_entries = audit.read_audit(res.run_id)
        self.assertEqual(len(audit_entries), 1)
        self.assertEqual(audit_entries[0]["tool"], "track_order")
        self.assertEqual(audit_entries[0]["transport"], "mcp")


if __name__ == "__main__":
    unittest.main()
