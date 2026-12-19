"""Tests for the reviewer handoff loop through the two-role Web API (A6.2, A6.3, C6.1).

Blocked policy draft -> support ticket in the staff queue -> staff reply -> customer reads it.
"""

from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from helpdesk.contracts import Chunk
from helpdesk.model import ModelReply
from helpdesk.rag.citations import check_citations
from helpdesk.runtime.services import fake_services
from helpdesk.web import SALHandler

STAFF_TOKEN = "secret-staff-demo"
QUESTION = "Máy được bảo hành bao lâu?"
WRONG_DRAFT = (
    "Bảo hành phần cứng 24 tháng kể từ ngày nhận máy cho các lỗi kỹ thuật đủ điều kiện [warranty#1]."
)
STAFF_REPLY = (
    "Theo chính sách hiện hành [warranty#1], bảo hành phần cứng là 12 tháng kể từ ngày nhận máy."
)


def scripted_chat(messages, tools):
    """Offline chat: classify as policy_question, then draft the wrong 24-month answer."""
    system = messages[0]["content"]
    if "Phân loại mục đích" in system:
        return ModelReply(json.dumps({"intent": "policy_question", "order_id": None, "phone": None}))
    return ModelReply(content=WRONG_DRAFT)


@contextmanager
def fake_chat_for_mode(_mode):
    yield scripted_chat, "offline-scripted"


class StaffHandoffWebTests(unittest.TestCase):
    def setUp(self):
        self.services = fake_services()
        # Make sure the policy branch retrieves warranty#1 from the corpus.
        self.services.search_policy = lambda query, k=3: [
            Chunk(
                id="warranty#1",
                title="Thời hạn bảo hành phần cứng",
                text="Bảo hành phần cứng 12 tháng kể từ ngày nhận máy cho các lỗi kỹ thuật đủ điều kiện.",
                source="knowledge/policies/warranty.md",
            )
        ][:k]
        self.services.check_citations = check_citations
        self.enterContext(patch("helpdesk.web.get_staff_token", return_value=STAFF_TOKEN))
        self.enterContext(patch("helpdesk.web._chat_for_mode", fake_chat_for_mode))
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

    def _blocked_chat(self):
        status, body = self._request(
            "POST",
            "/api/chat",
            payload={
                "customer_id": "KH001",
                "session_id": "s1",
                "question": QUESTION,
                "mode": "real",
            },
        )
        self.assertEqual(status, 200)
        return body["run"]

    def test_wrong_draft_is_blocked_into_a_support_ticket_in_staff_queue(self):
        run = self._blocked_chat()
        self.assertEqual(run["status"], "handoff")
        self.assertEqual(run["stop_reason"], "handoff")
        self.assertIsNotNone(run["ticket_id"])
        self.assertIn(run["ticket_id"], run["answer"])

        reviewer_events = [e for e in run["trace"] if e.get("event") == "reviewer_check"]
        self.assertEqual(reviewer_events[0]["verdict"], "handoff")
        self.assertIn("24", reviewer_events[0]["reason"])
        self.assertIn("12", reviewer_events[0]["reason"])

        staff_headers = {"X-Staff-Token": STAFF_TOKEN}
        _, queue = self._request("GET", "/api/staff/queue", headers=staff_headers)
        self.assertEqual([item["ticket_id"] for item in queue["support"]], [run["ticket_id"]])
        self.assertEqual(queue["approvals"], [])
        ticket = queue["support"][0]
        self.assertEqual(ticket["kind"], "support")
        self.assertEqual(ticket["status"], "open")
        self.assertEqual(ticket["evidence"][0]["draft"], WRONG_DRAFT)
        self.assertIn("warranty#1", ticket["evidence"][0]["chunk_ids"])
        self.assertEqual(len(self.services.state.ledger), 0)

    def test_staff_reply_reaches_the_customer_and_other_customers_are_forbidden(self):
        run = self._blocked_chat()
        ticket_id = run["ticket_id"]
        staff_headers = {"X-Staff-Token": STAFF_TOKEN}

        with self.assertRaises(HTTPError) as no_token:
            self._request(
                "POST",
                f"/api/staff/tickets/{ticket_id}/reply",
                payload={"text": STAFF_REPLY, "staff_name": "NV01"},
            )
        self.assertEqual(no_token.exception.code, 403)

        _, replied = self._request(
            "POST",
            f"/api/staff/tickets/{ticket_id}/reply",
            payload={"text": STAFF_REPLY, "staff_name": "NV01"},
            headers=staff_headers,
        )
        self.assertEqual(replied["ticket"]["status"], "resolved")
        self.assertEqual(replied["ticket"]["staff_reply"], STAFF_REPLY)
        self.assertEqual(replied["ticket"]["decided_by"], "NV01")

        _, customer_view = self._request("GET", f"/api/tickets/{ticket_id}?customer_id=KH001")
        self.assertEqual(customer_view["ticket"]["status"], "resolved")
        self.assertIn("12 tháng", customer_view["ticket"]["staff_reply"])

        with self.assertRaises(HTTPError) as other_customer:
            self._request("GET", f"/api/tickets/{ticket_id}?customer_id=KH002")
        self.assertEqual(other_customer.exception.code, 403)

    def test_home_page_exposes_the_staff_support_queue(self):
        with urlopen(self.base, timeout=5) as response:
            page = response.read().decode("utf-8")
        self.assertIn('id="support-list"', page)
        self.assertIn('id="staff-token"', page)


if __name__ == "__main__":
    unittest.main()

