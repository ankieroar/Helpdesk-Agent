"""Validate shared contracts against all JSON fixtures in tests/fixtures/."""

import json
import unittest
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from helpdesk.config import AS_OF, DATA_DIR
from helpdesk.contracts import (
    ChatRequest,
    Chunk,
    Fact,
    OrderDetail,
    Proposal,
    TicketView,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


class ContractFixtureTests(unittest.TestCase):
    def test_as_of_is_fixed_for_demo_and_eval(self):
        self.assertEqual(AS_OF.isoformat(), "2026-12-15")

    def test_all_shared_fixtures_validate_against_contracts(self):
        chunks = TypeAdapter(list[Chunk]).validate_json(
            (FIXTURES_DIR / "chunks.json").read_text(encoding="utf-8")
        )
        proposals = TypeAdapter(list[Proposal]).validate_json(
            (FIXTURES_DIR / "proposals.json").read_text(encoding="utf-8")
        )
        tickets = TypeAdapter(list[TicketView]).validate_json(
            (FIXTURES_DIR / "tickets.json").read_text(encoding="utf-8")
        )
        facts = TypeAdapter(list[Fact]).validate_json(
            (FIXTURES_DIR / "facts.json").read_text(encoding="utf-8")
        )
        orders = TypeAdapter(list[OrderDetail]).validate_json(
            (DATA_DIR / "orders.json").read_text(encoding="utf-8")
        )
        samples = json.loads((FIXTURES_DIR / "chat_samples.json").read_text(encoding="utf-8"))
        for sample in samples:
            ChatRequest.model_validate(sample["request"])

        self.assertEqual(chunks[0].id, "warranty#1")
        self.assertEqual(proposals[0].amount_vnd, 12990000)
        self.assertEqual(tickets[0].status, "pending_approval")
        self.assertEqual(facts[0].customer_id, "KH001")
        self.assertEqual(len(orders), 20)

    def test_chat_request_rejects_client_role_spoofing_field(self):
        with self.assertRaises(ValidationError):
            ChatRequest.model_validate({
                "customer_id": "KH001",
                "session_id": "s1",
                "question": "Tra TM1001",
                "role": "staff",
            })

    def test_eval_cases_a_fixture_contains_c01_and_c03(self):
        cases = json.loads((FIXTURES_DIR / "eval_cases_a.json").read_text(encoding="utf-8"))
        self.assertEqual([case["id"] for case in cases], ["c01", "c03"])
