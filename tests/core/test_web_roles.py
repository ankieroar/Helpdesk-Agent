"""Tests for two-role Web API, STAFF_TOKEN authorization, and customer ticket polling (A2.5, A3.3)."""

from http.server import ThreadingHTTPServer
import json
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from helpdesk.runtime.services import fake_services
from helpdesk.web import SALHandler


class TwoRoleWebTests(unittest.TestCase):
    def setUp(self):
        self.services = fake_services()
        self.enterContext(patch("helpdesk.web.get_staff_token", return_value="secret-staff-demo"))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), SALHandler))
        server.services = self.services  # type: ignore[attr-defined]
        self.base = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, daemon=True, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

    def _request(self, method, path, payload=None, headers=None):
        req_headers = dict(headers or {})
        data = None
        if payload is not None:
            req_headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = Request(self.base + path, data=data, headers=req_headers, method=method)
        with urlopen(req, timeout=5) as response:
            return response.status, json.load(response)

    def test_home_exposes_staff_panel_and_customer_controls(self):
        with urlopen(self.base, timeout=5) as response:
            page = response.read().decode("utf-8")
        self.assertIn('id="open-staff"', page)
        self.assertIn('id="customer-id"', page)
        self.assertIn('id="new-session"', page)

    def test_customer_cannot_call_staff_endpoints_even_with_spoofed_role(self):
        with self.assertRaises(HTTPError) as queue_err:
            self._request("GET", "/api/staff/queue")
        self.assertEqual(queue_err.exception.code, 403)

        with self.assertRaises(HTTPError) as decision_err:
            self._request(
                "POST",
                "/api/staff/tickets/T001/decision",
                payload={"decision": "approve", "staff_name": "KH001", "role": "staff"},
            )
        self.assertEqual(decision_err.exception.code, 403)

        with self.assertRaises(HTTPError) as chat_role_err:
            self._request(
                "POST",
                "/api/chat",
                payload={"question": "Hoàn tiền TM1003", "mode": "offline", "role": "staff"},
            )
        self.assertEqual(chat_role_err.exception.code, 400)

    def test_refund_approval_flow_locks_after_decision_and_scopes_ticket_access(self):
        status, chat_body = self._request(
            "POST",
            "/api/chat",
            payload={
                "customer_id": "KH003",
                "session_id": "s3",
                "question": "Laptop trong đơn TM1003 bị lỗi màn hình, mình muốn hoàn tiền.",
                "mode": "offline",
            },
        )
        self.assertEqual(status, 200)
        run = chat_body["run"]
        self.assertEqual(run["status"], "pending_approval")
        ticket_id = run["ticket_id"]
        self.assertTrue(ticket_id)
        self.assertEqual(len(self.services.state.ledger), 0)

        staff_headers = {"X-Staff-Token": "secret-staff-demo"}
        _, queue = self._request("GET", "/api/staff/queue", headers=staff_headers)
        self.assertEqual([item["ticket_id"] for item in queue["approvals"]], [ticket_id])

        # Manual reply must not be allowed to bypass approval on a refund ticket.
        with self.assertRaises(HTTPError) as reply_err:
            self._request(
                "POST",
                f"/api/staff/tickets/{ticket_id}/reply",
                payload={"text": "OK duyệt nhé", "staff_name": "NV01"},
                headers=staff_headers,
            )
        self.assertEqual(reply_err.exception.code, 409)

        # Staff approves once -> ledger gets exactly 1 entry.
        _, decided = self._request(
            "POST",
            f"/api/staff/tickets/{ticket_id}/decision",
            payload={"decision": "approve", "staff_name": "NV01", "note": "Đã kiểm tra lỗi"},
            headers=staff_headers,
        )
        self.assertEqual(decided["ticket"]["status"], "approved")
        self.assertEqual(len(self.services.state.ledger), 1)

        # Second decision attempt is locked (409) and does not duplicate ledger.
        with self.assertRaises(HTTPError) as dup_err:
            self._request(
                "POST",
                f"/api/staff/tickets/{ticket_id}/decision",
                payload={"decision": "approve", "staff_name": "NV01"},
                headers=staff_headers,
            )
        self.assertEqual(dup_err.exception.code, 409)
        self.assertEqual(len(self.services.state.ledger), 1)

        # KH003 can read their own ticket status; KH001 is forbidden (403).
        _, own_ticket = self._request("GET", f"/api/tickets/{ticket_id}?customer_id=KH003")
        self.assertEqual(own_ticket["ticket"]["status"], "approved")
        with self.assertRaises(HTTPError) as other_err:
            self._request("GET", f"/api/tickets/{ticket_id}?customer_id=KH001")
        self.assertEqual(other_err.exception.code, 403)

    def test_handoff_support_reply_visible_to_customer(self):
        _, chat_body = self._request(
            "POST",
            "/api/chat",
            payload={
                "customer_id": "KH001",
                "session_id": "s1",
                "question": "Chính sách thuê máy theo giờ của cửa hàng như thế nào?",
                "mode": "offline",
            },
        )
        run = chat_body["run"]
        self.assertEqual(run["status"], "handoff")
        ticket_id = run["ticket_id"]

        staff_headers = {"X-Staff-Token": "secret-staff-demo"}
        _, queue = self._request("GET", "/api/staff/queue", headers=staff_headers)
        self.assertEqual([item["ticket_id"] for item in queue["support"]], [ticket_id])

        _, replied = self._request(
            "POST",
            f"/api/staff/tickets/{ticket_id}/reply",
            payload={"text": "Hiện CNTNUS Tech chưa có dịch vụ thuê máy theo giờ.", "staff_name": "NV02"},
            headers=staff_headers,
        )
        self.assertEqual(replied["ticket"]["status"], "resolved")

        _, customer_view = self._request("GET", f"/api/tickets/{ticket_id}?customer_id=KH001")
        self.assertIn("chưa có dịch vụ thuê máy theo giờ", customer_view["ticket"]["staff_reply"])
