"""Wiring tests: real BM25 + citation checker injected into fake_services() for chat() (A3.1, #6)."""

import unittest

from helpdesk.agent import chat
from helpdesk.contracts import ChatRequest
from helpdesk.rag.citations import check_citations
from helpdesk.rag.retriever import search_policy
from helpdesk.runtime.services import fake_services


def rag_services():
    """fake_services() with C's real search_policy and check_citations wired in."""
    services = fake_services()
    services.search_policy = search_policy
    services.check_citations = check_citations
    return services


class PolicyBranchWithRealRagTests(unittest.TestCase):
    def test_warranty_question_is_answered_with_warranty_1_citation_and_trace(self):
        services = rag_services()
        result = chat(
            ChatRequest(customer_id="KH001", session_id="s1", question="Máy được bảo hành bao lâu?"),
            services,
        )
        self.assertEqual(result.status, "answered")
        self.assertIn("12 tháng", result.answer)
        self.assertIn("[warranty#1]", result.answer)
        self.assertEqual([citation.id for citation in result.citations], ["warranty#1"])

        rag_events = [event for event in result.trace if event.get("event") == "rag_search"]
        self.assertEqual(len(rag_events), 1)
        self.assertIn("warranty#1", rag_events[0]["chunk_ids"])
        citation_events = [event for event in result.trace if event.get("event") == "citation_check"]
        self.assertEqual(len(citation_events), 1)
        self.assertTrue(citation_events[0]["ok"])
        self.assertEqual(len(services.state.tickets), 0)

    def test_policy_only_return_question_answers_with_returns_1_and_no_ticket(self):
        services = rag_services()
        result = chat(
            ChatRequest(
                customer_id="KH001",
                session_id="s1",
                question="Đổi máy trong bao lâu, có cần xác nhận lỗi không?",
            ),
            services,
        )
        self.assertEqual(result.status, "answered")
        self.assertIsNone(result.ticket_id)
        self.assertIn("[returns#1]", result.answer)
        self.assertEqual([citation.id for citation in result.citations], ["returns#1"])
        self.assertEqual(len(services.state.tickets), 0)
        self.assertFalse(any(event.get("event") == "skill_loaded" for event in result.trace))

    def test_unrelated_policy_question_hands_off_to_staff(self):
        services = rag_services()
        result = chat(
            ChatRequest(
                customer_id="KH001",
                session_id="s1",
                question="Chính sách thuê máy theo giờ của cửa hàng như thế nào?",
            ),
            services,
        )
        self.assertEqual(result.status, "handoff")
        self.assertIsNotNone(result.ticket_id)
        self.assertEqual(len(services.state.tickets), 1)
        self.assertEqual(services.state.tickets[result.ticket_id].kind, "support")
        rag_events = [event for event in result.trace if event.get("event") == "rag_search"]
        self.assertEqual(rag_events[0]["chunk_ids"], [])

    def test_refund_flow_citations_are_inside_the_retrieved_top_3(self):
        services = rag_services()
        result = chat(
            ChatRequest(
                customer_id="KH003",
                session_id="s3",
                question="Laptop trong đơn TM1003 bị lỗi màn hình, mình muốn hoàn tiền.",
            ),
            services,
        )
        self.assertEqual(result.status, "pending_approval")
        citation_ids = {citation.id for citation in result.citations}
        self.assertIn("returns#1", citation_ids)
        self.assertIn("refunds#1", citation_ids)
        top_ids = {chunk.id for chunk in search_policy("đổi máy hoàn tiền 7 ngày", 3)}
        self.assertTrue(citation_ids.issubset(top_ids))


if __name__ == "__main__":
    unittest.main()
