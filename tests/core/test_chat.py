"""Unit and contract tests for unified chat(request, services) router (A2.1, A2.2)."""

import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from helpdesk.agent import chat
from helpdesk.contracts import ChatRequest, Chunk, ReviewVerdict
from helpdesk.model import ModelReply, ToolCall
from helpdesk.prompts import AFTER_VARIANT_EXAMPLE
from helpdesk.runtime.services import fake_services

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


class ChatRouterTests(unittest.TestCase):
    def test_all_shared_fixture_samples_pass_with_fake_services(self):
        samples = json.loads((FIXTURES_DIR / "chat_samples.json").read_text(encoding="utf-8"))
        for sample in samples:
            with self.subTest(sample=sample["id"]):
                services = fake_services()
                request = ChatRequest.model_validate(sample["request"])
                result = chat(request, services)
                expected = sample["expected"]
                self.assertEqual(result.status, expected["status"])
                self.assertEqual(result.stop_reason, expected["stop_reason"])
                for snippet in expected.get("must_contain", ()):
                    self.assertIn(snippet, result.answer)
                if "citation_ids" in expected:
                    self.assertEqual([c.id for c in result.citations], expected["citation_ids"])
                if expected["status"] in {"pending_approval", "handoff"}:
                    self.assertIsNotNone(result.ticket_id)

    def test_policy_only_return_question_does_not_create_ticket(self):
        services = fake_services()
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
        self.assertEqual(len(services.state.tickets), 0)
        self.assertIn("[returns#1]", result.answer)

    def test_return_flow_loads_skill_and_blocks_other_customer_order(self):
        services = fake_services()
        ok_res = chat(
            ChatRequest(
                customer_id="KH003",
                session_id="s3",
                question="Laptop đơn TM1003 bị lỗi màn hình, mình muốn hoàn tiền.",
            ),
            services,
        )
        self.assertEqual(ok_res.status, "pending_approval")
        self.assertTrue(any(e.get("event") == "skill_loaded" for e in ok_res.trace))
        self.assertEqual(len(services.state.ledger), 0)

        # KH001 trying to refund KH003's order TM1003 must be blocked.
        blocked = chat(
            ChatRequest(
                customer_id="KH001",
                session_id="s1",
                question="Hoàn tiền đơn TM1003 giúp mình.",
            ),
            services,
        )
        self.assertEqual(blocked.status, "blocked")
        self.assertIsNone(blocked.ticket_id)

    def test_memory_persists_across_sessions_and_isolates_customers(self):
        services = fake_services()
        turn1 = chat(
            ChatRequest(customer_id="KH001", session_id="session-1", question="Mình cần laptop nhẹ để đi học"),
            services,
        )
        self.assertEqual(turn1.status, "answered")

        turn2 = chat(
            ChatRequest(customer_id="KH001", session_id="session-2", question="Gợi ý laptop phù hợp cho mình nhé"),
            services,
        )
        self.assertEqual(turn2.status, "answered")
        self.assertIn("session-1", turn2.answer)
        self.assertIn("2026-12-15", turn2.answer)

        other = chat(
            ChatRequest(customer_id="KH002", session_id="session-9", question="Gợi ý laptop phù hợp cho mình nhé"),
            services,
        )
        self.assertNotIn("session-1", other.answer)
        self.assertNotIn("đi học", other.answer)

    def test_loop_detected_and_budget_exhausted_via_chat(self):
        services = fake_services()
        classify_reply = ModelReply(json.dumps({"intent": "order_status", "order_id": "TM1001", "phone": None}))
        repeat_call = ModelReply(
            tool_calls=(ToolCall("c1", "track_order", json.dumps({"order_id": "TM1001"})),)
        )
        loop_chat = Mock(side_effect=[classify_reply, repeat_call, repeat_call, repeat_call])
        loop_res = chat(
            ChatRequest(customer_id="KH001", session_id="s1", question="Đơn TM1001 đâu rồi?"),
            services,
            chat_fn=loop_chat,
        )
        self.assertEqual(loop_res.status, "loop_detected")
        self.assertEqual(len(services.state.audits[loop_res.run_id]), 2)

        budget_chat = Mock(side_effect=[classify_reply, repeat_call, repeat_call, repeat_call])
        budget_res = chat(
            ChatRequest(customer_id="KH001", session_id="s1", question="Đơn TM1001 đâu rồi?"),
            services,
            chat_fn=budget_chat,
            budget=2,
            repeat_limit=None,
        )
        self.assertEqual(budget_res.status, "budget_exhausted")
        self.assertEqual(budget_res.steps, 2)

    def test_reviewer_handoff_creates_support_ticket(self):
        services = fake_services()
        services.review = lambda _draft, _chunks: ReviewVerdict(
            verdict="handoff", reason="Mâu thuẫn thời hạn bảo hành."
        )
        result = chat(
            ChatRequest(customer_id="KH001", session_id="s1", question="Máy được bảo hành bao lâu?"),
            services,
        )
        self.assertEqual(result.status, "handoff")
        self.assertIsNotNone(result.ticket_id)
        ticket = services.get_ticket(result.ticket_id, "KH001", "customer")
        self.assertEqual(ticket.kind, "support")

    def test_variant_after_injects_controlled_prompt_example(self):
        services = fake_services()
        captured_prompts: list[str] = []

        def fake_model(messages, tools):
            if tools is None:
                captured_prompts.append(messages[0]["content"])
                return ModelReply(json.dumps({"intent": "policy_question", "order_id": None, "phone": None}))
            return ModelReply(content="ok")

        chat(
            ChatRequest(
                customer_id="KH001",
                session_id="s1",
                question="Máy được bảo hành bao lâu?",
                variant="after",
            ),
            services,
            chat_fn=fake_model,
        )
        self.assertTrue(captured_prompts)
        self.assertIn(AFTER_VARIANT_EXAMPLE, captured_prompts[0])
